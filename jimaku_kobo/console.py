"""コンソール窓（コマンドプロンプトのように処理の出力をそのまま見せる窓）。

ffmpeg の出力、faster-whisper / モデルのダウンロードの表示、翻訳の記録、
エラーの全文をここに流す。「全文をコピー」でそのまま共有できる。
"""

from __future__ import annotations

import io
import logging
import sys
import threading
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QTextCursor
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget


class _Hub(QObject):
    # (本文, 種類) 種類: 0=通常 / 1=後で上書きされる行（「\r」で終わる進捗表示）/ 2=進捗表示の確定行
    line = Signal(str, int)


_hub: _Hub | None = None
_backlog: list[tuple[str, int]] = []
_lock = threading.Lock()


def hub() -> _Hub:
    global _hub
    if _hub is None:
        _hub = _Hub()
    return _hub


def write(text: str, kind: int = 0) -> None:
    """どのスレッドからでも呼べる。"""
    for line in text.splitlines() or [""]:
        with _lock:
            if kind and _backlog and _backlog[-1][1] == 1:
                _backlog.pop()
            _backlog.append((line, kind))
            if len(_backlog) > 20000:
                del _backlog[:5000]
        hub().line.emit(line, kind)


def command(args: list[str]) -> None:
    import subprocess

    write("> " + subprocess.list2cmdline(args))


class _Stream(io.TextIOBase):
    """標準出力・標準エラーを受けてコンソールに流す（元の出力先にも書く）。"""

    def __init__(self, original):
        self.original = original
        self.buf = ""
        self.after_r = False

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        if self.original is not None:
            try:
                self.original.write(s)
            except Exception:  # noqa: BLE001
                pass
        self.buf += s
        while True:
            i_n, i_r = self.buf.find("\n"), self.buf.find("\r")
            idx = min(x for x in (i_n, i_r) if x >= 0) if (i_n >= 0 or i_r >= 0) else -1
            if idx < 0:
                break
            piece, sep, self.buf = self.buf[:idx], self.buf[idx], self.buf[idx + 1:]
            if piece.strip():
                if sep == "\r":
                    write(piece, 1)
                else:
                    write(piece, 2 if self.after_r else 0)
                self.after_r = sep == "\r"
        return len(s)

    def flush(self) -> None:
        if self.original is not None:
            try:
                self.original.flush()
            except Exception:  # noqa: BLE001
                pass


class _LogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            write(self.format(record))
        except Exception:  # noqa: BLE001
            pass


def install() -> None:
    """標準出力・標準エラー・ログをコンソールに集める（起動時に 1 回）。"""
    hub()
    sys.stdout = _Stream(sys.stdout)
    sys.stderr = _Stream(sys.stderr)
    handler = _LogHandler()
    handler.setFormatter(logging.Formatter("[%(name)s] %(levelname)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    for name in ("faster_whisper", "jimaku_kobo"):
        logging.getLogger(name).setLevel(logging.INFO)
    write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 字幕工房 コンソール開始")


class ConsoleWindow(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("字幕工房 - コンソール")
        self.resize(900, 520)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self._last_kind = 0

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(20000)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setStyleHint(QFont.Monospace)
        self.view.setFont(font)
        self.view.setStyleSheet("QPlainTextEdit { background: #0c0c0c; color: #e6e6e6; }")

        self.copy_btn = QPushButton("全文をコピー")
        self.copy_btn.clicked.connect(self.copy_all)
        clear_btn = QPushButton("消去")
        clear_btn.clicked.connect(self.clear)
        close_btn = QPushButton("閉じる")
        close_btn.clicked.connect(self.hide)
        row = QHBoxLayout()
        row.addWidget(QLabel("処理の出力とエラーの全文がここに表示されます。"))
        row.addStretch(1)
        row.addWidget(self.copy_btn)
        row.addWidget(clear_btn)
        row.addWidget(close_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(self.view, 1)
        lay.addLayout(row)

        with _lock:
            backlog = list(_backlog)
        for text, ow in backlog:
            self._append(text, ow)
        hub().line.connect(self._append)

    def _append(self, text: str, kind: int) -> None:
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        if kind and self._last_kind == 1:
            cur = self.view.textCursor()
            cur.movePosition(QTextCursor.End)
            cur.select(QTextCursor.BlockUnderCursor)
            cur.removeSelectedText()
        self.view.appendPlainText(text)
        self._last_kind = kind
        if at_bottom:
            bar.setValue(bar.maximum())
        self.copy_btn.setText("全文をコピー")

    def copy_all(self) -> None:
        QGuiApplication.clipboard().setText(self.view.toPlainText())
        self.copy_btn.setText("コピーしました ✓")

    def clear(self) -> None:
        self.view.clear()
        with _lock:
            _backlog.clear()
