"""faster-whisper による文字起こし（すべてこの PC の中で処理）。"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable

from .errors import AppError, Cancelled, check_cancel
from .subtitles import Sub

# 統計送信などを止める（モデルの初回ダウンロード以外は外部に通信しない）
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# (モデル名, 表示名)
MODELS = [
    ("large-v3", "large-v3（精度優先・遅い）"),
    ("large-v3-turbo", "large-v3-turbo（精度と速さのバランス）"),
    ("medium", "medium（速さ優先）"),
    ("small", "small（さらに速い・精度低め）"),
]

# (言語コード, 表示名)
LANGUAGES = [
    ("auto", "自動判定"),
    ("en", "英語"),
    ("ko", "韓国語"),
    ("zh", "中国語"),
    ("fr", "フランス語"),
    ("de", "ドイツ語"),
    ("es", "スペイン語"),
    ("it", "イタリア語"),
    ("pt", "ポルトガル語"),
    ("ru", "ロシア語"),
    ("th", "タイ語"),
    ("hi", "ヒンディー語"),
    ("ja", "日本語"),
]

LogCb = Callable[[str], None]
ProgressCb = Callable[[float, float | None], None]


def _cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


def _load_model(name: str, device: str, log: LogCb):
    from faster_whisper import WhisperModel

    compute = "float16" if device == "cuda" else "int8"
    log(f"モデル「{name}」を読み込んでいます（{device} / {compute}）。初回はダウンロードに数分〜数十分かかります…")
    return WhisperModel(name, device=device, compute_type=compute, cpu_threads=os.cpu_count() or 4)


def transcribe(
    wav: Path, model_name: str, device_pref: str, language: str,
    log: LogCb, progress: ProgressCb, cancel: threading.Event | None,
) -> tuple[list[Sub], str]:
    """音声を文字起こしする。戻り値は (字幕のリスト, 判定された言語コード)。"""
    if device_pref == "auto":
        devices = ["cuda", "cpu"] if _cuda_available() else ["cpu"]
    else:
        devices = [device_pref]

    last_error: Exception | None = None
    for device in devices:
        check_cancel(cancel)
        subs: list[Sub] = []
        try:
            model = _load_model(model_name, device, log)
            check_cancel(cancel)
            segments, info = model.transcribe(
                str(wav),
                language=None if language == "auto" else language,
                beam_size=5,
                vad_filter=True,  # 無音・BGM だけの部分を飛ばして誤認識を減らす
                condition_on_previous_text=False,  # 同じ文の繰り返し暴走を防ぐ
            )
            log(f"言語: {info.language}（確度 {info.language_probability:.0%}）、音声の長さ {info.duration / 60:.1f} 分")
            total = info.duration or 1.0
            started = time.monotonic()
            for seg in segments:
                check_cancel(cancel)
                text = seg.text.strip()
                if text:
                    subs.append(Sub(start=seg.start, end=seg.end, text=text))
                frac = min(seg.end / total, 1.0)
                elapsed = time.monotonic() - started
                eta = elapsed * (1 - frac) / frac if frac > 0.01 else None
                progress(frac, eta)
            progress(1.0, 0)
            return subs, info.language
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            last_error = e
            if device == "cuda" and "cpu" in devices and not subs:
                log(f"GPU（CUDA）で動かせなかったため CPU でやり直します: {e}")
                continue
            raise
    raise AppError("文字起こしに失敗しました。", repr(last_error))
