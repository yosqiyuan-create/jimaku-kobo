"""アプリ共通の例外。"""

from __future__ import annotations

import threading


class Cancelled(Exception):
    """利用者が「中止」を押した。"""


class AppError(Exception):
    """利用者に見せる説明付きのエラー。details には調査用の全文を入れる。"""

    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.message = message
        self.details = details

    def __str__(self) -> str:
        return self.message + (f"\n\n{self.details}" if self.details else "")


def check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()
