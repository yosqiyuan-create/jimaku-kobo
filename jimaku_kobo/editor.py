"""焼き込み前の字幕一覧画面（訳文だけを直せる）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .subtitles import Sub, fmt_time

COL_NO, COL_TIME, COL_SRC, COL_JA = range(4)


class SubtitleEditor(QDialog):
    def __init__(self, subs: list[Sub], engine: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("字幕の確認・修正")
        self.resize(1100, 720)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.subs = subs

        info = QLabel(
            f"字幕 {len(subs)} 件（翻訳: {engine}）。右端の「日本語訳」をダブルクリックすると直せます。"
            "固有名詞の誤訳などは下の「一括置換」も使えます。直さずにそのまま書き出しても構いません。"
        )
        info.setWordWrap(True)

        self.table = QTableWidget(len(subs), 4)
        self.table.setHorizontalHeaderLabels(["番号", "時間", "原文", "日本語訳（編集できます）"])
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(COL_NO, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(COL_TIME, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(COL_SRC, QHeaderView.Stretch)
        hdr.setSectionResizeMode(COL_JA, QHeaderView.Stretch)

        grey = QColor(120, 120, 120)
        for r, sub in enumerate(subs):
            fixed = [str(r + 1), f"{fmt_time(sub.start)}\n{fmt_time(sub.end)}", sub.text]
            for c, val in enumerate(fixed):
                item = QTableWidgetItem(val)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if c != COL_SRC:
                    item.setForeground(grey)
                self.table.setItem(r, c, item)
            self.table.setItem(r, COL_JA, QTableWidgetItem(sub.ja))
        self.table.resizeRowsToContents()
        self.table.itemChanged.connect(lambda item: self.table.resizeRowToContents(item.row()))

        # 一括置換
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("置換前（例: ジョン・スミス）")
        self.repl_edit = QLineEdit()
        self.repl_edit.setPlaceholderText("置換後")
        repl_btn = QPushButton("訳文を一括置換")
        repl_btn.clicked.connect(self._replace_all)
        rep_row = QHBoxLayout()
        rep_row.addWidget(QLabel("一括置換:"))
        rep_row.addWidget(self.find_edit, 1)
        rep_row.addWidget(QLabel("→"))
        rep_row.addWidget(self.repl_edit, 1)
        rep_row.addWidget(repl_btn)

        cancel_btn = QPushButton("書き出さずに閉じる")
        cancel_btn.clicked.connect(self._confirm_close)
        ok_btn = QPushButton("この内容で書き出す（MP4 と SRT）")
        ok_btn.setDefault(True)
        ok_btn.setStyleSheet("font-weight: bold; padding: 6px 14px;")
        ok_btn.clicked.connect(self._accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(info)
        lay.addWidget(self.table, 1)
        lay.addLayout(rep_row)
        lay.addLayout(btn_row)

    def _collect(self) -> None:
        for r, sub in enumerate(self.subs):
            item = self.table.item(r, COL_JA)
            sub.ja = item.text().strip() if item else sub.ja

    def _replace_all(self) -> None:
        old = self.find_edit.text()
        new = self.repl_edit.text()
        if not old:
            return
        count = 0
        for r in range(self.table.rowCount()):
            item = self.table.item(r, COL_JA)
            if item and old in item.text():
                count += item.text().count(old)
                item.setText(item.text().replace(old, new))
        QMessageBox.information(self, "一括置換", f"{count} か所を置き換えました。" if count else "見つかりませんでした。")

    def _accept(self) -> None:
        if self.table.state() == QAbstractItemView.EditingState:
            self.table.setFocus()  # 編集中のセルを確定させる
        self._collect()
        self.accept()

    def _confirm_close(self) -> None:
        self._collect()
        self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._collect()
        super().closeEvent(event)
