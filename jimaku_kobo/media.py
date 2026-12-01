"""ffmpeg を使った音声の取り出しと字幕の焼き込み。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from . import console
from .errors import AppError, check_cancel

ProgressCb = Callable[[float, float | None], None]  # (割合 0〜1, 残り秒 or None)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
_ffmpeg_cache: str | None = None


def _run_quiet(args: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=_NO_WINDOW,
    )


def _has_libass(exe: str) -> bool:
    try:
        out = _run_quiet([exe, "-hide_banner", "-filters"]).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(re.search(r"\ssubtitles\s", out))


def find_ffmpeg() -> str:
    """字幕焼き込み（libass）に対応した ffmpeg を探す。

    PC に入っている ffmpeg を優先し、無い・対応していない場合は
    アプリに同梱（imageio-ffmpeg）のものを使う。
    """
    global _ffmpeg_cache
    if _ffmpeg_cache:
        return _ffmpeg_cache
    candidates = []
    system = shutil.which("ffmpeg")
    if system:
        candidates.append(system)
    try:
        import imageio_ffmpeg

        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # noqa: BLE001  同梱版が無くても PC の ffmpeg で動けばよい
        pass
    for exe in candidates:
        if _has_libass(exe):
            _ffmpeg_cache = exe
            return exe
    raise AppError(
        "字幕の焼き込みに対応した ffmpeg が見つかりませんでした。",
        "探した場所:\n" + ("\n".join(candidates) or "（なし）")
        + "\n\nセットアップをやり直すか、ffmpeg（libass 入り）をインストールしてください。",
    )


def probe(path: Path) -> dict:
    """動画の長さ（秒）と音声の有無を調べる。"""
    exe = find_ffmpeg()
    res = _run_quiet([exe, "-hide_banner", "-i", str(path)])
    err = res.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m and "Stream #" not in err:
        raise AppError("動画ファイルを読み込めませんでした。", err)
    duration = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 0.0
    return {
        "duration": duration,
        "has_audio": bool(re.search(r"Stream #\S+.*: Audio:", err)),
        "has_video": bool(re.search(r"Stream #\S+.*: Video:", err)),
        "info": err,
    }


def _run_ffmpeg(
    args: list[str],
    duration: float,
    progress: ProgressCb | None,
    cancel: threading.Event | None,
    cwd: str | None = None,
    what: str = "ffmpeg",
) -> None:
    exe = find_ffmpeg()
    cmd = [exe, "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    console.command(cmd)
    log: deque[str] = deque(maxlen=400)

    def read_err() -> None:
        for line in proc.stderr:
            line = line.rstrip()
            log.append(line)
            console.write(line)

    t_err = threading.Thread(target=read_err, daemon=True)
    t_err.start()
    started = time.monotonic()
    try:
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.kill()
                break
            key, _, val = line.strip().partition("=")
            if key == "out_time_us" and duration > 0 and progress:
                try:
                    done = int(val) / 1_000_000
                except ValueError:
                    continue
                frac = min(max(done / duration, 0.0), 1.0)
                elapsed = time.monotonic() - started
                eta = elapsed * (1 - frac) / frac if frac > 0.01 else None
                progress(frac, eta)
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        t_err.join(timeout=5)
    check_cancel(cancel)
    if proc.returncode != 0:
        raise AppError(
            f"{what}に失敗しました（ffmpeg 終了コード {proc.returncode}）。",
            "実行したコマンド:\n" + subprocess.list2cmdline(cmd)
            + (f"\n作業フォルダ: {cwd}" if cwd else "")
            + "\n\nffmpeg の出力（最後の部分）:\n" + "\n".join(log),
        )
    if progress:
        progress(1.0, 0)


def extract_audio(src: Path, wav: Path, duration: float, progress: ProgressCb | None = None,
                  cancel: threading.Event | None = None) -> None:
    """文字起こし用に 16kHz モノラルの WAV を取り出す（最初の音声トラック）。"""
    _run_ffmpeg(
        ["-i", str(src), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
        duration, progress, cancel, what="音声の取り出し",
    )


# ---- 日本語フォント --------------------------------------------------------

# (フォントファイル, libass に渡すファミリー名)
_FONT_CANDIDATES = {
    "darwin": [
        ("/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc", "Hiragino Sans"),
        ("/System/Library/Fonts/ヒラギノ角ゴシック W5.ttc", "Hiragino Sans"),
        ("/System/Library/Fonts/ヒラギノ角ゴシック W4.ttc", "Hiragino Sans"),
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", "Hiragino Sans GB"),
    ],
    "win32": [
        (r"C:\Windows\Fonts\YuGothB.ttc", "Yu Gothic"),
        (r"C:\Windows\Fonts\YuGothM.ttc", "Yu Gothic"),
        (r"C:\Windows\Fonts\meiryob.ttc", "Meiryo"),
        (r"C:\Windows\Fonts\meiryo.ttc", "Meiryo"),
        (r"C:\Windows\Fonts\msgothic.ttc", "MS Gothic"),
    ],
    "linux": [
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "Noto Sans CJK JP"),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "Noto Sans CJK JP"),
        ("/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf", "IPAGothic"),
        ("/usr/share/fonts/truetype/fonts-japanese-gothic.ttf", "IPAGothic"),
    ],
}


def _pick_font() -> tuple[str | None, str]:
    key = "darwin" if sys.platform == "darwin" else "win32" if sys.platform == "win32" else "linux"
    windir = os.environ.get("WINDIR")
    for path, family in _FONT_CANDIDATES[key]:
        if key == "win32" and windir:
            path = path.replace(r"C:\Windows", windir)
        if os.path.exists(path):
            return path, family
    return None, ""


def burn_subtitles(
    src: Path, srt: Path, out: Path, duration: float, *,
    font_name: str = "", font_size: int = 20, crf: int = 20, has_audio: bool = True,
    progress: ProgressCb | None = None, cancel: threading.Event | None = None,
) -> None:
    """字幕を映像に焼き込んで MP4（H.264 + AAC）で書き出す。"""
    with tempfile.TemporaryDirectory(prefix="jimaku_") as tmp:
        # パスの特殊文字（: \ ' など）で ffmpeg のフィルター指定が壊れないよう、
        # 字幕とフォントは作業フォルダにコピーして相対パスで渡す。
        shutil.copyfile(srt, os.path.join(tmp, "subs.srt"))
        fonts_opt = ""
        family = font_name.strip()
        if not family:
            font_file, family = _pick_font()
            if font_file:
                os.makedirs(os.path.join(tmp, "fonts"))
                shutil.copyfile(font_file, os.path.join(tmp, "fonts", "jp" + Path(font_file).suffix))
                fonts_opt = ":fontsdir=fonts"
        style = f"FontSize={int(font_size)},Outline=2,Shadow=0,MarginV=24,BorderStyle=1"
        if family:
            style = f"FontName={family}," + style
        style = style.replace("'", "")
        vf = (
            "bwdif=mode=send_frame:deint=interlaced,"  # TV 録画のインターレースだけを解除
            f"subtitles=subs.srt:charenc=UTF-8{fonts_opt}:force_style='{style}',"
            "format=yuv420p"
        )
        args = ["-i", str(src.resolve()), "-map", "0:v:0"]
        if has_audio:
            args += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k", "-ac", "2"]
        args += [
            "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", str(int(crf)),
            "-movflags", "+faststart", "-sn", "-dn", str(out.resolve()),
        ]
        try:
            _run_ffmpeg(args, duration, progress, cancel, cwd=tmp, what="字幕の焼き込み")
        except BaseException:
            try:
                out.unlink(missing_ok=True)  # 中途半端なファイルを残さない
            except OSError:
                pass
            raise
