"""エラーの全文を表示し、「全文をコピー」できる窓。"""

from __future__ import annotations

import platform
import sys
import traceback

from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__
from .errors import AppError


def format_exception(exc: BaseException) -> tuple[str, str]:
    """(利用者向けの一文, 全文) を返す。"""
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    env = f"{APP_NAME} {__version__} / Python {sys.version.split()[0]} / {platform.platform()}"
    if isinstance(exc, AppError):
        summary = exc.message
        full = f"{exc.message}\n\n{exc.details}\n\n---- 詳細 ----\n{env}\n{tb}"
    else:
        summary = f"予期しないエラーが起きました: {type(exc).__name__}: {exc}"
        full = f"{summary}\n\n---- 詳細 ----\n{env}\n{tb}"
    return summary, full


class ErrorDialog(QDialog):
    def __init__(self, summary: str, full_text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} - エラー")
        self.resize(760, 480)
        self._full = full_text

        head = QLabel(summary)
        head.setWordWrap(True)
        head.setStyleSheet("font-weight: bold; color: #c0392b;")

        body = QPlainTextEdit(full_text)
        body.setReadOnly(True)
        body.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))

        self.copy_btn = QPushButton("全文をコピー")
        self.copy_btn.clicked.connect(self._copy)
        close_btn = QPushButton("閉じる")
        close_btn.clicked.connect(self.accept)
        close_btn.setDefault(True)

        row = QHBoxLayout()
        row.addWidget(QLabel("下の全文をコピーして伝えると、原因を調べやすくなります。\n処理の流れは「コンソール」窓でも確認できます。"))
        row.addStretch(1)
        row.addWidget(self.copy_btn)
        row.addWidget(close_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addWidget(body, 1)
        lay.addLayout(row)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._full)
        self.copy_btn.setText("コピーしました ✓")


def show_error(exc_or_summary: BaseException | str, full_text: str | None = None,
               parent: QWidget | None = None) -> None:
    if isinstance(exc_or_summary, BaseException):
        summary, full = format_exception(exc_or_summary)
    else:
        summary, full = exc_or_summary, full_text or exc_or_summary
    try:  # コンソール窓にも全文を残す
        from . import console

        console.write("----- エラー全文 -----\n" + full + "\n----------------------")
    except Exception:  # noqa: BLE001
        pass
    ErrorDialog(summary, full, parent).exec()


def install_excepthook() -> None:
    """想定外のエラーでもアプリを落とさず、全文を窓で表示する。"""

    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        exc.__traceback__ = tb
        if QApplication.instance() is not None:
            show_error(exc, parent=QApplication.activeWindow())
        else:
            sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook
