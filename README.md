# 字幕工房

日本語字幕の無い動画（海外映画のファイル、テレビ録画の m2ts など）に日本語字幕を付けて、
**字幕を焼き込んだ MP4** と **SRT ファイル** を書き出すデスクトップアプリです。Mac / Windows 両対応。

## できること（段階1）

1. 動画ファイル（mp4 / mkv / m2ts / ts / mov など）を選ぶ（ドラッグ＆ドロップ可）
   - **他で作った SRT 字幕も読み込めます**（「SRT を選ぶ…」またはドラッグ＆ドロップ）。
     読み込んだ場合は文字起こしを飛ばし、外国語なら翻訳、日本語ならそのまま一覧画面へ進みます。
     動画と同じ名前の `.srt` が同じフォルダにあれば自動で読み込みます（使わない時は「外す」）。
     文字コードは UTF-8 / UTF-16 / Shift_JIS に対応。
2. 音声を **この PC の中で** faster-whisper により文字起こし
   - モデルを選べます: `large-v3`（精度優先）/ `large-v3-turbo`（バランス）/ `medium`（速さ優先）/ `small`
   - 進捗（％）と残り時間の目安を表示
3. 字幕を日本語に翻訳
   - 本命は **Gemini**（自分の無料 API キー）。モデル名は「設定」で差し替え可能、「使えるモデルを取得」で一覧から選べます
   - キーが無い・失敗した時は **無料の翻訳ルート（Google → Bing の無料窓口）** に自動で切り替え
4. 焼き込み前に字幕の一覧画面で訳文を直せます（固有名詞の一括置換つき）。直さずに進むことも可
5. 元の動画と同じフォルダに保存
   - `元の名前_字幕付き.mp4`（字幕焼き込み・H.264 + AAC）
   - `元の名前_日本語.srt`

エラーが起きた時は全文を窓で表示し、「全文をコピー」ボタンでそのまま共有できます。
「コンソール」ボタンで、コマンドプロンプトのように処理の出力（ffmpeg・文字起こし・モデルのダウンロード・翻訳）
とエラーの全文を流す窓を開けます。この窓にも「全文をコピー」ボタンがあります。

## 外部への送信について

- 文字起こし・字幕の焼き込みはすべてこの PC の中で処理します（音声・映像は外部に送りません）。
- 外部に送るのは **翻訳する字幕の文章だけ** です（通常は Gemini）。
  Gemini が使えない時の無料ルートでは Google / Microsoft に送られます。これを避けたい場合は
  「設定」の「無料の翻訳ルートに自動で切り替える」を外してください。
- 初回のみ、文字起こしモデル（Hugging Face）をダウンロードします（large-v3 は約 3GB）。
- 有料 API・課金要素はありません。

## API キーの保存場所

API キーはアプリの「設定」に保存され、**このリポジトリの中には保存されません**。

- Mac: `~/Library/Application Support/JimakuKobo/settings.json`
- Windows: `%APPDATA%\JimakuKobo\settings.json`

Gemini の API キーは [Google AI Studio](https://aistudio.google.com/apikey) で無料で発行できます。

## セットアップ

前提: **Python 3.10 以上**（3.12 推奨。<https://www.python.org/downloads/>）。
ffmpeg は自動で同梱版が入ります（PC に libass 入りの ffmpeg があればそちらを使います）。

- **Mac**: `setup_mac.command` をダブルクリック
  （「開発元を確認できない」と出たら、右クリック →「開く」）
- **Windows**: `setup_windows.bat` をダブルクリック

完了するとデスクトップに「字幕工房」が作られます。手動で行う場合:

```sh
python3 install.py              # 部品のインストール + デスクトップに起動アイコン
.venv/bin/python -m jimaku_kobo # 起動（Windows は .venv\Scripts\python -m jimaku_kobo）
```

## 処理時間の目安

文字起こしは CPU だと動画の長さと同程度〜数倍かかることがあります（`large-v3` の場合）。
急ぐ時は `medium` や `large-v3-turbo` を選んでください。Windows で NVIDIA GPU がある場合は自動で使います。

## 構成

```
jimaku_kobo/
  app.py              メイン画面と処理の流れ
  transcribe.py       faster-whisper による文字起こし
  translate.py        Gemini / 無料翻訳ルート
  media.py            ffmpeg（音声の取り出し・字幕の焼き込み）
  editor.py           字幕の確認・修正画面
  settings_dialog.py  設定画面
  error_dialog.py     エラー全文表示（全文をコピー）
  console.py          コンソール窓（処理の出力をそのまま表示・全文をコピー）
  settings.py         設定の読み書き（OS のユーザー設定フォルダ）
  subtitles.py        SRT の書き出し
install.py            セットアップ（仮想環境 + デスクトップの起動アイコン）
```

## 今後（段階2の予定）

- 字幕タイミングの微調整
- 用語集（名前の訳の統一）
- 複数ファイルの一括処理
