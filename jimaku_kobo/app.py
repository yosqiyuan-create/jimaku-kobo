"""メイン画面と処理の流れ。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__
from . import console
from . import settings as settings_mod
from .editor import SubtitleEditor
from .error_dialog import format_exception, install_excepthook, show_error
from .errors import AppError, Cancelled
from .subtitles import Sub, fmt_clock, load_srt, looks_japanese, write_srt

VIDEO_EXTS = ["mp4", "mkv", "m2ts", "mts", "ts", "mov", "avi", "wmv", "webm", "m4v", "mpg", "mpeg", "flv"]


def output_paths(src: Path) -> tuple[Path, Path]:
    """出力先（元の動画と同じフォルダ）。既にあれば (2), (3)… を付ける。"""
    n = 1
    while True:
        suffix = "" if n == 1 else f" ({n})"
        mp4 = src.with_name(f"{src.stem}_字幕付き{suffix}.mp4")
        srt = src.with_name(f"{src.stem}_日本語{suffix}.srt")
        if not mp4.exists() and not srt.exists():
            return mp4, srt
        n += 1


# ---- 裏で動く処理 -----------------------------------------------------------


class Worker(QThread):
    log = Signal(str)
    stage = Signal(str)
    progress = Signal(float, object)  # 割合 0〜1, 残り秒 or None
    failed = Signal(str, str)  # 一文, 全文
    cancelled = Signal()

    def __init__(self):
        super().__init__()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            self.work()
        except Cancelled:
            self.cancelled.emit()
        except BaseException as e:  # noqa: BLE001
            summary, full = format_exception(e)
            self.failed.emit(summary, full)

    def work(self) -> None:
        raise NotImplementedError

    def _p(self, frac: float, eta: float | None) -> None:
        self.progress.emit(frac, eta)


class SubtitleWorker(Worker):
    """①〜③: 音声の取り出し → 文字起こし → 翻訳。"""

    done = Signal(list, str, dict)  # 字幕, 翻訳ルート, 動画情報

    def __init__(self, src: Path, opts: dict):
        super().__init__()
        self.src = src
        self.opts = opts

    def work(self) -> None:
        from . import media

        t0 = time.monotonic()
        self.stage.emit("動画を調べています…")
        info = media.probe(self.src)
        if not info["has_video"]:
            raise AppError("この動画には映像トラックがありません。", info["info"])
        self.log.emit(f"動画の長さ: {fmt_clock(info['duration'])}")

        srt_path = self.opts.get("srt_path")
        if srt_path:
            subs, lang = self._load_external(Path(srt_path))
        else:
            subs, lang = self._transcribe(info)
        self._translate(subs, lang, t0, info)

    def _load_external(self, srt_path: Path) -> tuple[list[Sub], str]:
        self.stage.emit("① 字幕ファイルを読み込んでいます（文字起こしは行いません）…")
        try:
            subs = load_srt(srt_path)
        except OSError as e:
            raise AppError("字幕ファイルを読み込めませんでした。", f"{srt_path}\n{e}") from e
        if not subs:
            raise AppError("字幕ファイルから字幕を読み取れませんでした。",
                           f"{srt_path}\nSRT 形式（「00:00:01,000 --> 00:00:03,000」の行がある）か確認してください。")
        lang = self.opts["source_language"]
        if lang == "auto":
            lang = "ja" if looks_japanese(subs) else "auto"
        self.log.emit(f"字幕ファイルを読み込みました: {len(subs)} 件"
                      + ("（日本語の字幕と判断）" if lang == "ja" else ""))
        self.progress.emit(1.0, 0)
        return subs, lang

    def _transcribe(self, info: dict) -> tuple[list[Sub], str]:
        from . import media, transcribe

        if not info["has_audio"]:
            raise AppError("この動画には音声トラックがありません。", info["info"])
        with tempfile.TemporaryDirectory(prefix="jimaku_") as tmp:
            wav = Path(tmp) / "audio.wav"
            self.stage.emit("① 音声を取り出しています…")
            media.extract_audio(self.src, wav, info["duration"], self._p, self.cancel_event)

            self.stage.emit("② 文字起こし中（faster-whisper）…")
            self.progress.emit(-1.0, None)  # モデル読み込み中は進捗不明
            subs, lang = transcribe.transcribe(
                wav, self.opts["whisper_model"], self.opts["whisper_device"], self.opts["source_language"],
                self.log.emit, self._p, self.cancel_event,
            )
        if not subs:
            raise AppError("文字起こしの結果が空でした（台詞が見つかりませんでした）。",
                           "音声が無音・音楽のみの可能性があります。元の言語を指定して再度お試しください。")
        self.log.emit(f"文字起こし完了: {len(subs)} 件")
        return subs, lang

    def _translate(self, subs: list[Sub], lang: str, t0: float, info: dict) -> None:
        from . import translate

        if lang == "ja" or not self.opts["translate"]:
            for s in subs:
                s.ja = s.text
            engine = "翻訳なし（元が日本語）" if lang == "ja" else "翻訳なし"
        else:
            self.stage.emit("③ 日本語に翻訳しています…")
            self.progress.emit(0.0, None)
            ja, engine = translate.translate_all(
                [s.text for s in subs], lang, self.opts, self.log.emit, self._p, self.cancel_event,
            )
            for s, t in zip(subs, ja):
                s.ja = t
            self.log.emit(f"翻訳完了（{engine}）")
        self.log.emit(f"ここまでの所要時間: {fmt_clock(time.monotonic() - t0)}")
        self.done.emit(subs, engine, info)


class BurnWorker(Worker):
    """⑤: 字幕を焼き込んだ MP4 を書き出す。"""

    done = Signal(str)

    def __init__(self, src: Path, srt: Path, out: Path, info: dict, opts: dict):
        super().__init__()
        self.src, self.srt, self.out, self.info, self.opts = src, srt, out, info, opts

    def work(self) -> None:
        from . import media

        self.stage.emit("⑤ 字幕を焼き込んで MP4 を書き出しています…")
        self.progress.emit(0.0, None)
        media.burn_subtitles(
            self.src, self.srt, self.out, self.info["duration"],
            font_name=self.opts.get("font_name", ""), font_size=self.opts.get("font_size", 20),
            crf=self.opts.get("video_crf", 20), has_audio=self.info["has_audio"],
            progress=self._p, cancel=self.cancel_event,
        )
        self.done.emit(str(self.out))


# ---- メイン画面 -------------------------------------------------------------


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}  {__version__}")
        self.resize(820, 600)
        self.setAcceptDrops(True)
        self.settings = settings_mod.load()
        self.worker: Worker | None = None
        self.src: Path | None = None

        from .transcribe import LANGUAGES, MODELS

        # ① 動画
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("動画ファイル（mp4 / mkv / m2ts など）を選ぶか、ここにドラッグ＆ドロップ")
        self.path_edit.setReadOnly(True)
        pick_btn = QPushButton("動画を選ぶ…")
        pick_btn.clicked.connect(self.pick_file)
        file_row = QHBoxLayout()
        file_row.addWidget(self.path_edit, 1)
        file_row.addWidget(pick_btn)

        self.srt_edit = QLineEdit()
        self.srt_edit.setPlaceholderText("任意: 他で作った SRT 字幕を使う場合に指定（文字起こしを飛ばします）")
        self.srt_edit.setReadOnly(True)
        srt_btn = QPushButton("SRT を選ぶ…")
        srt_btn.clicked.connect(self.pick_srt)
        self.srt_clear_btn = QPushButton("外す")
        self.srt_clear_btn.clicked.connect(lambda: self.set_srt(None))
        self.srt_clear_btn.setEnabled(False)
        srt_row = QHBoxLayout()
        srt_row.addWidget(self.srt_edit, 1)
        srt_row.addWidget(srt_btn)
        srt_row.addWidget(self.srt_clear_btn)
        self.srt: Path | None = None
        self._srt_auto = False

        # ② ③ オプション
        self.model_combo = QComboBox()
        for value, label in MODELS:
            self.model_combo.addItem(label, value)
        self.model_combo.setCurrentIndex(max(0, self.model_combo.findData(self.settings["whisper_model"])))
        self.lang_combo = QComboBox()
        for value, label in LANGUAGES:
            self.lang_combo.addItem(label, value)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(self.settings["source_language"])))
        self.translate_chk = QCheckBox("日本語に翻訳する")
        self.translate_chk.setChecked(True)
        self.engine_label = QLabel()
        self.engine_label.setStyleSheet("color: gray;")
        self._update_engine_label()

        form = QFormLayout()
        form.addRow("① 動画", file_row)
        form.addRow("    字幕ファイル", srt_row)
        form.addRow("② 文字起こしモデル", self.model_combo)
        form.addRow("    元の言語", self.lang_combo)
        tr_row = QHBoxLayout()
        tr_row.addWidget(self.translate_chk)
        tr_row.addWidget(self.engine_label, 1)
        form.addRow("③ 翻訳", tr_row)

        # 実行
        self.start_btn = QPushButton("開始")
        self.start_btn.setStyleSheet("font-weight: bold; padding: 8px 24px;")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton("中止")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        settings_btn = QPushButton("設定…")
        settings_btn.clicked.connect(self.open_settings)
        console_btn = QPushButton("コンソール")
        console_btn.setToolTip("処理の出力（ffmpeg・文字起こし・翻訳）とエラーの全文を表示する窓を開きます")
        console_btn.clicked.connect(self.show_console)
        run_row = QHBoxLayout()
        run_row.addWidget(settings_btn)
        run_row.addWidget(console_btn)
        run_row.addStretch(1)
        run_row.addWidget(self.cancel_btn)
        run_row.addWidget(self.start_btn)

        # 進捗
        self.stage_label = QLabel("動画を選んで「開始」を押してください。")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setFormat("%p%")
        self.eta_label = QLabel("")
        bar_row = QHBoxLayout()
        bar_row.addWidget(self.bar, 1)
        bar_row.addWidget(self.eta_label)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.addLayout(form)
        lay.addLayout(run_row)
        lay.addSpacing(6)
        lay.addWidget(self.stage_label)
        lay.addLayout(bar_row)
        copy_log_btn = QPushButton("記録をコピー")
        copy_log_btn.clicked.connect(
            lambda: (QApplication.clipboard().setText(self.log_view.toPlainText()), copy_log_btn.setText("コピーしました ✓")))
        self.log_view.textChanged.connect(lambda: copy_log_btn.setText("記録をコピー"))
        log_head = QHBoxLayout()
        log_head.addWidget(QLabel("記録"))
        log_head.addStretch(1)
        log_head.addWidget(copy_log_btn)
        lay.addLayout(log_head)
        lay.addWidget(self.log_view, 1)
        self.console_win: console.ConsoleWindow | None = None
        self.setCentralWidget(central)

    # ---- 入力 ----

    def _update_engine_label(self) -> None:
        s = self.settings
        if s.get("gemini_api_key"):
            text = f"Gemini（{s.get('gemini_model')}）"
            if s.get("use_free_fallback", True):
                text += "／失敗時は無料ルート"
        elif s.get("use_free_fallback", True):
            text = "API キー未設定のため無料ルート（Google / Bing）"
        else:
            text = "翻訳ルートがありません（設定を確認してください）"
        self.engine_label.setText(text)

    def set_source(self, path: str) -> None:
        self.src = Path(path)
        self.path_edit.setText(str(self.src))
        self.settings["last_dir"] = str(self.src.parent)
        if self.srt is not None and self._srt_auto:
            self.set_srt(None)  # 前の動画用に自動で入れた字幕は外す
        if self.srt is None:
            sibling = self.src.with_suffix(".srt")
            if sibling.exists():
                self.set_srt(str(sibling))
                self._srt_auto = True
                self.append_log(f"同じ名前の字幕ファイルが見つかったので読み込みます: {sibling.name}（使わない場合は「外す」）")

    def set_srt(self, path: str | None) -> None:
        self.srt = Path(path) if path else None
        self._srt_auto = False
        self.srt_edit.setText(str(self.srt) if self.srt else "")
        self.srt_clear_btn.setEnabled(self.srt is not None)
        self.model_combo.setEnabled(self.srt is None and self.worker is None)

    def pick_srt(self) -> None:
        start = str(self.src.parent) if self.src else (self.settings.get("last_dir") or str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(self, "字幕ファイル（SRT）を選ぶ", start,
                                              "SRT 字幕 (*.srt *.SRT);;すべてのファイル (*)")
        if path:
            self.set_srt(path)

    def pick_file(self) -> None:
        pattern = " ".join(f"*.{e} *.{e.upper()}" for e in VIDEO_EXTS)
        path, _ = QFileDialog.getOpenFileName(
            self, "動画を選ぶ", self.settings.get("last_dir") or str(Path.home()),
            f"動画ファイル ({pattern});;すべてのファイル (*)",
        )
        if path:
            self.set_source(path)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not urls or self.worker is not None:
            return
        for u in urls:
            if u.lower().endswith(".srt"):
                self.set_srt(u)
            else:
                self.set_source(u)

    def show_console(self) -> None:
        if self.console_win is None:
            self.console_win = console.ConsoleWindow(self)
        self.console_win.show()
        self.console_win.raise_()
        self.console_win.activateWindow()

    def open_settings(self) -> None:
        from .settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = dlg.data
            self._update_engine_label()

    # ---- 実行 ----

    def _opts(self) -> dict:
        opts = dict(self.settings)
        opts["whisper_model"] = self.model_combo.currentData()
        opts["source_language"] = self.lang_combo.currentData()
        opts["translate"] = self.translate_chk.isChecked()
        opts["srt_path"] = str(self.srt) if self.srt else ""
        return opts

    def _busy(self, busy: bool) -> None:
        self.start_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        for w in (self.lang_combo, self.translate_chk, self.srt_clear_btn):
            w.setEnabled(not busy)
        self.model_combo.setEnabled(not busy and self.srt is None)
        self.srt_clear_btn.setEnabled(not busy and self.srt is not None)

    def _connect(self, w: Worker) -> None:
        w.log.connect(self.append_log)
        w.stage.connect(self.on_stage)
        w.progress.connect(self.on_progress)
        w.failed.connect(self.on_failed)
        w.cancelled.connect(self.on_cancelled)
        self.worker = w

    def start(self) -> None:
        if not self.src or not self.src.exists():
            QMessageBox.information(self, APP_NAME, "先に動画ファイルを選んでください。")
            return
        if self.srt and not self.srt.exists():
            QMessageBox.information(self, APP_NAME, "指定した字幕ファイルが見つかりません。選び直すか「外す」を押してください。")
            return
        opts = self._opts()
        self.settings["whisper_model"] = opts["whisper_model"]
        self.settings["source_language"] = opts["source_language"]
        try:
            settings_mod.save(self.settings)
        except OSError:
            pass
        self.log_view.clear()
        self.append_log(f"動画: {self.src}")
        if self.srt:
            self.append_log(f"字幕ファイル: {self.srt}")
        w = SubtitleWorker(self.src, opts)
        self._connect(w)
        w.done.connect(self.on_subtitles_ready)
        self._busy(True)
        self.t_start = time.monotonic()
        w.start()

    def cancel(self) -> None:
        if self.worker:
            self.worker.cancel_event.set()
            self.stage_label.setText("中止しています…")
            self.cancel_btn.setEnabled(False)

    def append_log(self, text: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {text}"
        self.log_view.appendPlainText(line)
        console.write(line)

    def on_stage(self, text: str) -> None:
        self.stage_label.setText(text)
        self.append_log(text)

    def on_progress(self, frac: float, eta) -> None:
        if frac < 0:
            self.bar.setRange(0, 0)  # 動きだけ見せる
            self.eta_label.setText("準備中…")
            return
        self.bar.setRange(0, 1000)
        self.bar.setValue(int(frac * 1000))
        self.eta_label.setText(f"残り 約 {fmt_clock(eta)}" if eta is not None else "残り時間を計算中…")

    def _finish_worker(self) -> None:
        if self.worker:
            self.worker.wait(2000)
        self.worker = None
        self._busy(False)
        self.bar.setRange(0, 1000)
        self.eta_label.setText("")

    def on_failed(self, summary: str, full: str) -> None:
        self._finish_worker()
        self.stage_label.setText("エラーで止まりました。")
        self.append_log("エラー: " + summary)
        show_error(summary, full, self)

    def on_cancelled(self) -> None:
        self._finish_worker()
        self.bar.setValue(0)
        self.stage_label.setText("中止しました。")
        self.append_log("中止しました。")

    def on_subtitles_ready(self, subs: list[Sub], engine: str, info: dict) -> None:
        self._finish_worker()
        src = self.src
        mp4, srt = output_paths(src)
        # 編集前の状態もすぐ保存しておく（後の工程で失敗しても字幕は残る）
        try:
            write_srt(srt, subs)
            self.append_log(f"字幕を保存しました: {srt}")
        except OSError as e:
            show_error(AppError("SRT ファイルを保存できませんでした。", f"{srt}\n{e}"), parent=self)
            return

        self.stage_label.setText("④ 字幕を確認・修正してください。")
        self.bar.setValue(1000)
        editor = SubtitleEditor(subs, engine, self)
        accepted = editor.exec()
        try:
            write_srt(srt, editor.subs)  # 直した内容で上書き
        except OSError as e:
            show_error(AppError("SRT ファイルを保存できませんでした。", f"{srt}\n{e}"), parent=self)
            return
        if not accepted:
            self.stage_label.setText("MP4 は書き出さずに終了しました（字幕 SRT は保存済み）。")
            self.append_log(f"MP4 は書き出しませんでした。字幕: {srt}")
            return

        w = BurnWorker(src, srt, mp4, info, dict(self.settings))
        self._connect(w)
        w.done.connect(lambda out: self.on_burn_done(Path(out), srt))
        self._busy(True)
        w.start()

    def on_burn_done(self, mp4: Path, srt: Path) -> None:
        self._finish_worker()
        self.bar.setValue(1000)
        total = fmt_clock(time.monotonic() - self.t_start)
        self.stage_label.setText(f"完了しました（所要 {total}）。")
        self.append_log(f"MP4: {mp4}")
        self.append_log(f"SRT: {srt}")
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setText(f"書き出しが完了しました。\n\n{mp4.name}\n{srt.name}\n\n保存場所: {mp4.parent}")
        open_btn = box.addButton("フォルダを開く", QMessageBox.AcceptRole)
        box.addButton("閉じる", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            reveal(mp4)

    def closeEvent(self, e) -> None:  # noqa: N802
        if self.worker is not None:
            if QMessageBox.question(self, APP_NAME, "処理中です。中止して終了しますか？") != QMessageBox.Yes:
                e.ignore()
                return
            self.worker.cancel_event.set()
            self.worker.wait(10000)
        e.accept()


def reveal(path: Path) -> None:
    """ファイルを Finder / エクスプローラーで表示する。"""
    try:
        if sys.platform == "darwin":
            subprocess.run(["open", "-R", str(path)], check=False)
        elif sys.platform == "win32":
            subprocess.run(["explorer", "/select,", str(path)], check=False)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
    except OSError:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def main() -> None:
    if sys.platform == "win32":
        try:  # タスクバーのアイコンを Python ではなくこのアプリとして扱わせる
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JimakuKobo.App")
        except Exception:  # noqa: BLE001
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    console.install()
    install_excepthook()
    win = MainWindow()
    win.show()
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        win.set_source(sys.argv[1])
    sys.exit(app.exec())
