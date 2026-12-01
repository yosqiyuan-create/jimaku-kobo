"""アプリ設定の読み書き。

設定ファイル（API キーを含む）は OS のユーザー設定フォルダに保存し、
リポジトリの中には一切置かない。
  Mac:     ~/Library/Application Support/JimakuKobo/settings.json
  Windows: %APPDATA%\\JimakuKobo\\settings.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from platformdirs import user_config_dir

from . import APP_ID

DEFAULTS: dict = {
    # 翻訳
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "use_free_fallback": True,
    # 文字起こし
    "whisper_model": "large-v3",
    "whisper_device": "auto",
    "source_language": "auto",
    # 書き出し
    "font_name": "",  # 空なら OS 標準の日本語フォントを自動で使う
    "font_size": 20,
    "video_crf": 20,
    # その他
    "last_dir": "",
}


def config_dir() -> Path:
    return Path(user_config_dir(APP_ID, appauthor=False, roaming=True))


def config_path() -> Path:
    return config_dir() / "settings.json"


def load() -> dict:
    data = dict(DEFAULTS)
    path = config_path()
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass  # 壊れていたら既定値で起動する
    return data


def save(data: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: data.get(k, v) for k, v in DEFAULTS.items()}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)  # API キーを本人以外が読めないようにする
        except OSError:
            pass
