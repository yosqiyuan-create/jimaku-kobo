"""字幕工房のセットアップ。

  python3 install.py          … 必要な部品を入れて、デスクトップに起動用アイコンを置く
  python3 install.py --no-shortcut … 部品だけ入れる

部品はこのフォルダの .venv に入るので、PC 全体の Python 環境は汚さない。
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
APP_TITLE = "字幕工房"


def venv_python(gui: bool = False) -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / ("pythonw.exe" if gui else "python.exe")
    return VENV / "bin" / "python"


def desktop_dir() -> Path:
    if os.name == "nt":
        # OneDrive でデスクトップが移動している場合にも対応
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
            capture_output=True, text=True,
        ).stdout.strip()
        if out:
            return Path(out)
    return Path.home() / "Desktop"


def step(msg: str) -> None:
    print(f"\n=== {msg} ===", flush=True)


def install_packages() -> None:
    if not venv_python().exists():
        step("Python の仮想環境を作成")
        venv.EnvBuilder(with_pip=True).create(VENV)
    py = str(venv_python())
    step("必要な部品をインストール（数分かかります）")
    subprocess.check_call([py, "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call([py, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    step("動作確認")
    subprocess.check_call([py, "-c", "import PySide6, faster_whisper, requests, imageio_ffmpeg; "
                                     "from jimaku_kobo import media; print('ffmpeg:', media.find_ffmpeg())"],
                          cwd=ROOT)


def shortcut_mac(desktop: Path) -> Path:
    app = desktop / f"{APP_TITLE}.app"
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Info.plist").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>{APP_TITLE}</string>
  <key>CFBundleDisplayName</key><string>{APP_TITLE}</string>
  <key>CFBundleIdentifier</key><string>local.jimakukobo.app</string>
  <key>CFBundleExecutable</key><string>jimakukobo</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
""", encoding="utf-8")
    launcher = macos / "jimakukobo"
    log = Path.home() / "Library" / "Logs" / "JimakuKobo.log"
    launcher.write_text(
        "#!/bin/bash\n"
        f"cd '{ROOT}'\n"
        f"exec '{venv_python()}' -m jimaku_kobo \"$@\" >> '{log}' 2>&1\n",
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    return app


def shortcut_windows(desktop: Path) -> Path:
    lnk = desktop / f"{APP_TITLE}.lnk"
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        "$s.TargetPath = '{target}';"
        "$s.Arguments = '-m jimaku_kobo';"
        "$s.WorkingDirectory = '{wd}';"
        "$s.Description = '{title}';"
        "$s.Save()"
    ).format(lnk=str(lnk).replace("'", "''"), target=str(venv_python(gui=True)).replace("'", "''"),
             wd=str(ROOT).replace("'", "''"), title=APP_TITLE)
    # 日本語のパスを壊さないよう UTF-16 で渡す
    enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
    subprocess.check_call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc])
    return lnk


def shortcut_linux(desktop: Path) -> Path:
    f = desktop / "jimaku-kobo.desktop"
    f.write_text(
        "[Desktop Entry]\nType=Application\n"
        f"Name={APP_TITLE}\nExec='{venv_python()}' -m jimaku_kobo\nPath={ROOT}\nTerminal=false\n",
        encoding="utf-8",
    )
    f.chmod(0o755)
    return f


def main() -> None:
    if sys.version_info < (3, 10):
        sys.exit(f"Python 3.10 以上が必要です（今は {sys.version.split()[0]}）。python.org から 3.12 を入れてください。")
    install_packages()
    if "--no-shortcut" not in sys.argv:
        step("デスクトップに起動アイコンを作成")
        desktop = desktop_dir()
        desktop.mkdir(parents=True, exist_ok=True)
        if sys.platform == "darwin":
            made = shortcut_mac(desktop)
        elif os.name == "nt":
            made = shortcut_windows(desktop)
        else:
            made = shortcut_linux(desktop)
        print(f"作成しました: {made}")
    print("\nセットアップが完了しました。デスクトップの「字幕工房」から起動できます。")


if __name__ == "__main__":
    main()
