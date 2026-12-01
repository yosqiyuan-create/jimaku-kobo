"""設定画面。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from . import settings as settings_mod
from .error_dialog import show_error
from .translate import GEMINI_PRESETS, gemini_list_models, gemini_test


class SettingsDialog(QDialog):
    def __init__(self, data: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("設定")
        self.setMinimumWidth(560)
        self.data = dict(data)

        # ---- 翻訳 ----
        self.key_edit = QLineEdit(data.get("gemini_api_key", ""))
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("Google AI Studio で発行した API キー")
        show_key = QCheckBox("表示")
        show_key.toggled.connect(lambda on: self.key_edit.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        key_row = QHBoxLayout()
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(show_key)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItems(GEMINI_PRESETS)
        self.model_combo.setCurrentText(data.get("gemini_model", ""))
        fetch_btn = QPushButton("使えるモデルを取得")
        fetch_btn.clicked.connect(self._fetch_models)
        test_btn = QPushButton("接続テスト")
        test_btn.clicked.connect(self._test)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(fetch_btn)
        model_row.addWidget(test_btn)

        self.fallback_chk = QCheckBox("Gemini が使えない時は無料の翻訳ルート（Google / Bing）に自動で切り替える")
        self.fallback_chk.setChecked(bool(data.get("use_free_fallback", True)))

        note = QLabel(
            "無料枠のモデル名は変わることがあります。動かなくなったら「使えるモデルを取得」で選び直すか、"
            "名前を直接入力してください。外部に送るのは字幕の文章だけです"
            "（無料ルートに切り替わった時は Google / Microsoft にも送られます）。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")

        tr_box = QGroupBox("翻訳（Gemini）")
        tr_form = QFormLayout(tr_box)
        tr_form.addRow("API キー", key_row)
        tr_form.addRow("モデル名", model_row)
        tr_form.addRow(self.fallback_chk)
        tr_form.addRow(note)

        # ---- 文字起こし ----
        self.device_combo = QComboBox()
        for value, label in (("auto", "自動（NVIDIA GPU があれば使う）"), ("cpu", "CPU のみ"), ("cuda", "NVIDIA GPU（CUDA）")):
            self.device_combo.addItem(label, value)
        self.device_combo.setCurrentIndex(max(0, self.device_combo.findData(data.get("whisper_device", "auto"))))
        st_box = QGroupBox("文字起こし")
        st_form = QFormLayout(st_box)
        st_form.addRow("処理装置", self.device_combo)

        # ---- 書き出し ----
        self.font_edit = QLineEdit(data.get("font_name", ""))
        self.font_edit.setPlaceholderText("空欄なら自動（Mac: ヒラギノ角ゴ / Windows: 游ゴシック）")
        self.size_spin = QSpinBox()
        self.size_spin.setRange(8, 60)
        self.size_spin.setValue(int(data.get("font_size", 20)))
        self.crf_spin = QSpinBox()
        self.crf_spin.setRange(14, 30)
        self.crf_spin.setValue(int(data.get("video_crf", 20)))
        self.crf_spin.setToolTip("数字が小さいほど高画質・大きいファイル。18〜23 が目安。")
        out_box = QGroupBox("書き出し")
        out_form = QFormLayout(out_box)
        out_form.addRow("字幕フォント名", self.font_edit)
        out_form.addRow("字幕の大きさ", self.size_spin)
        out_form.addRow("画質（CRF、小さいほど高画質）", self.crf_spin)

        path_label = QLabel(f"設定の保存場所: {settings_mod.config_path()}")
        path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_label.setStyleSheet("color: gray; font-size: 11px;")
        path_label.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(tr_box)
        lay.addWidget(st_box)
        lay.addWidget(out_box)
        lay.addWidget(path_label)
        lay.addWidget(buttons)

    def _key(self) -> str:
        return self.key_edit.text().strip()

    def _fetch_models(self) -> None:
        if not self._key():
            QMessageBox.information(self, "設定", "先に API キーを入力してください。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            names = gemini_list_models(self._key())
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            show_error(e, parent=self)
            return
        QApplication.restoreOverrideCursor()
        current = self.model_combo.currentText()
        self.model_combo.clear()
        flash = [n for n in names if "flash" in n] + [n for n in names if "flash" not in n]
        self.model_combo.addItems(flash)
        self.model_combo.setCurrentText(current)
        self.model_combo.showPopup()

    def _test(self) -> None:
        if not self._key():
            QMessageBox.information(self, "設定", "先に API キーを入力してください。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            reply = gemini_test(self._key(), self.model_combo.currentText())
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            show_error(e, parent=self)
            return
        QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "接続テスト", f"Gemini に接続できました。\n\n「Good morning!」→「{reply}」")

    def _save(self) -> None:
        self.data.update(
            gemini_api_key=self._key(),
            gemini_model=self.model_combo.currentText().strip().removeprefix("models/"),
            use_free_fallback=self.fallback_chk.isChecked(),
            whisper_device=self.device_combo.currentData(),
            font_name=self.font_edit.text().strip(),
            font_size=self.size_spin.value(),
            video_crf=self.crf_spin.value(),
        )
        try:
            settings_mod.save(self.data)
        except Exception as e:  # noqa: BLE001
            show_error(e, parent=self)
            return
        self.accept()
