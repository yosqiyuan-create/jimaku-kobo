"""字幕の日本語翻訳。

本命は Gemini（利用者自身の無料 API キー）。キーが無い・失敗した時は
無料の翻訳ルート（Google → Bing の無料窓口）に自動で切り替える。
外部に送るのは字幕の文章だけで、音声や映像は一切送らない。
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Callable

import requests

from .errors import AppError, check_cancel

LogCb = Callable[[str], None]
ProgressCb = Callable[[float, float | None], None]

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_PRESETS = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-flash-latest"]
TIMEOUT = 120
UA = "Mozilla/5.0 (JimakuKobo subtitle translator)"

LANG_NAMES = {
    "en": "英語", "ko": "韓国語", "zh": "中国語", "fr": "フランス語", "de": "ドイツ語",
    "es": "スペイン語", "it": "イタリア語", "pt": "ポルトガル語", "ru": "ロシア語",
}


class GeminiFatal(Exception):
    """キー不正・モデル名違いなど、やり直しても直らない Gemini のエラー。"""


class GeminiRetryable(Exception):
    """回数制限（429）や一時的な障害。"""


# ---- Gemini ---------------------------------------------------------------


def _gemini_error_text(resp: requests.Response) -> str:
    try:
        err = resp.json().get("error", {})
        return f"HTTP {resp.status_code} {err.get('status', '')}: {err.get('message', '')}"
    except ValueError:
        return f"HTTP {resp.status_code}: {resp.text[:2000]}"


def _retry_delay(resp: requests.Response) -> float:
    try:
        for d in resp.json().get("error", {}).get("details", []):
            if "retryDelay" in d:
                return float(str(d["retryDelay"]).rstrip("s"))
    except (ValueError, TypeError):
        pass
    try:
        return float(resp.headers.get("Retry-After", 0))
    except ValueError:
        return 0


def gemini_list_models(api_key: str) -> list[str]:
    """このキーで使える（文章生成ができる）モデル名の一覧。"""
    resp = requests.get(f"{GEMINI_BASE}/models", params={"pageSize": 1000},
                        headers={"x-goog-api-key": api_key}, timeout=30)
    if resp.status_code != 200:
        raise AppError("Gemini のモデル一覧を取得できませんでした。", _gemini_error_text(resp))
    names = []
    for m in resp.json().get("models", []):
        if "generateContent" in m.get("supportedGenerationMethods", []):
            names.append(m["name"].removeprefix("models/"))
    return sorted(names)


def _gemini_call(api_key: str, model: str, prompt: str, json_schema: dict | None = None) -> str:
    model = model.strip().removeprefix("models/")
    body: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3},
    }
    if json_schema:
        body["generationConfig"]["responseMimeType"] = "application/json"
        body["generationConfig"]["responseSchema"] = json_schema
    try:
        resp = requests.post(f"{GEMINI_BASE}/models/{model}:generateContent", json=body,
                             headers={"x-goog-api-key": api_key}, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise GeminiRetryable(f"通信エラー: {e}") from e
    if resp.status_code == 429 or resp.status_code >= 500:
        err = GeminiRetryable(_gemini_error_text(resp))
        err.delay = _retry_delay(resp)  # type: ignore[attr-defined]
        raise err
    if resp.status_code != 200:
        raise GeminiFatal(_gemini_error_text(resp))
    data = resp.json()
    try:
        cand = data["candidates"][0]
        return "".join(p.get("text", "") for p in cand["content"]["parts"])
    except (KeyError, IndexError) as e:
        reason = data.get("promptFeedback") or (data.get("candidates") or [{}])[0].get("finishReason")
        raise GeminiRetryable(f"応答に訳文が含まれていません（{reason}）") from e


def gemini_test(api_key: str, model: str) -> str:
    try:
        return _gemini_call(api_key, model, "Translate into Japanese. Reply with the translation only: Good morning!").strip()
    except (GeminiFatal, GeminiRetryable) as e:
        raise AppError("Gemini への接続テストに失敗しました。", str(e)) from e


_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {"i": {"type": "INTEGER"}, "t": {"type": "STRING"}},
        "required": ["i", "t"],
    },
}


def _gemini_batch(api_key: str, model: str, lines: list[str], src_lang: str, context: list[str]) -> list[str]:
    lang = LANG_NAMES.get(src_lang, "外国語")
    items = [{"i": i, "t": t} for i, t in enumerate(lines)]
    prompt = (
        f"あなたは映画・テレビ番組の字幕翻訳者です。以下は{lang}の字幕（音声認識の結果なので誤りを含むことがあります）です。\n"
        "各行を自然で読みやすい日本語字幕に翻訳してください。\n"
        "規則:\n"
        "- 入力と同じ i を付け、全ての行を 1 行ずつ訳す（行の結合・分割・省略をしない）。\n"
        "- 字幕として短く簡潔に。話し言葉の口調・人物の関係性に合わせる。\n"
        "- 人名・地名などの固有名詞はカタカナ表記にする。\n"
        "- 訳文のみを返し、注釈は付けない。\n"
    )
    if context:
        prompt += "\n参考（直前の字幕、訳さなくてよい）:\n" + "\n".join(context) + "\n"
    prompt += "\n入力:\n" + json.dumps(items, ensure_ascii=False)
    raw = _gemini_call(api_key, model, prompt, _SCHEMA)
    try:
        arr = json.loads(raw)
        out = {int(x["i"]): str(x["t"]).strip() for x in arr}
    except (ValueError, TypeError, KeyError) as e:
        raise GeminiRetryable(f"応答の形式が不正です: {raw[:500]}") from e
    if not all(i in out for i in range(len(lines))):
        raise GeminiRetryable(f"訳文の行数が合いません（{len(out)}/{len(lines)} 行）")
    return [out[i] for i in range(len(lines))]


# ---- 無料ルート ------------------------------------------------------------


def _google_free(lines: list[str], src_lang: str) -> list[str]:
    """Google 翻訳の無料窓口。改行で束ねて送り、行数が合わなければ 1 行ずつ送る。"""

    def call(text: str) -> str:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": src_lang or "auto", "tl": "ja", "dt": "t", "q": text},
            headers={"User-Agent": UA}, timeout=30,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Google 無料翻訳 HTTP {resp.status_code}: {resp.text[:300]}")
        return "".join(part[0] for part in resp.json()[0] if part and part[0])

    joined = call("\n".join(lines))
    out = joined.split("\n")
    if len(out) == len(lines):
        return [x.strip() for x in out]
    return [call(line).strip() for line in lines]


_bing_token: tuple[str, float] | None = None


def _bing_free(lines: list[str], src_lang: str) -> list[str]:
    """Microsoft（Bing / Edge）翻訳の無料窓口。"""
    global _bing_token
    if not _bing_token or time.time() - _bing_token[1] > 500:
        r = requests.get("https://edge.microsoft.com/translate/auth", headers={"User-Agent": UA}, timeout=30)
        if r.status_code != 200 or not r.text:
            raise RuntimeError(f"Bing 無料翻訳の認証に失敗 HTTP {r.status_code}: {r.text[:300]}")
        _bing_token = (r.text.strip(), time.time())
    params = {"api-version": "3.0", "to": "ja"}
    if src_lang and src_lang != "auto" and src_lang in LANG_NAMES:
        params["from"] = src_lang
    resp = requests.post(
        "https://api-edge.cognitive.microsofttranslator.com/translate", params=params,
        headers={"Authorization": f"Bearer {_bing_token[0]}", "User-Agent": UA},
        json=[{"Text": t} for t in lines], timeout=60,
    )
    if resp.status_code != 200:
        _bing_token = None
        raise RuntimeError(f"Bing 無料翻訳 HTTP {resp.status_code}: {resp.text[:300]}")
    return [x["translations"][0]["text"].strip() for x in resp.json()]


def _free_batch(lines: list[str], src_lang: str, log: LogCb) -> tuple[list[str], str]:
    errors = []
    for name, fn in (("Google 無料翻訳", _google_free), ("Bing 無料翻訳", _bing_free)):
        for attempt in range(3):
            try:
                return fn(lines, src_lang), name
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}（{attempt + 1} 回目）: {e}")
                time.sleep(2 * (attempt + 1))
        log(f"{name} が使えないため、次の翻訳ルートを試します。")
    raise AppError("無料の翻訳ルートでも翻訳できませんでした。", "\n".join(errors))


def _chunks(lines: list[str], max_items: int, max_chars: int):
    start = 0
    while start < len(lines):
        end, size = start, 0
        while end < len(lines) and end - start < max_items and (size + len(lines[end]) < max_chars or end == start):
            size += len(lines[end]) + 1
            end += 1
        yield start, end
        start = end


# ---- 全体 -----------------------------------------------------------------


def translate_all(
    texts: list[str], src_lang: str, settings: dict,
    log: LogCb, progress: ProgressCb, cancel: threading.Event | None,
) -> tuple[list[str], str]:
    """全字幕を翻訳する。戻り値は (訳文のリスト, 使った翻訳ルートの説明)。"""
    lines = [re.sub(r"\s+", " ", t).strip() for t in texts]
    result: list[str] = [""] * len(lines)
    api_key = settings.get("gemini_api_key", "").strip()
    model = settings.get("gemini_model", "").strip()
    allow_free = settings.get("use_free_fallback", True)
    use_gemini = bool(api_key and model)
    used: set[str] = set()

    if not use_gemini:
        if not allow_free:
            raise AppError("翻訳できません。", "Gemini の API キーが未設定で、無料の翻訳ルートも「設定」で切ってあります。")
        log("Gemini の API キーが未設定のため、無料の翻訳ルートで翻訳します。")
    else:
        log(f"Gemini（{model}）で翻訳します。")

    chunks = list(_chunks(lines, 60 if use_gemini else 50, 4000))
    started = time.monotonic()
    last_call = 0.0
    for n, (a, b) in enumerate(chunks):
        check_cancel(cancel)
        batch = lines[a:b]
        done = False
        if use_gemini:
            tries = 0
            while not done:
                check_cancel(cancel)
                wait = 4.5 - (time.monotonic() - last_call)  # 無料枠の回数制限（毎分）に配慮
                if wait > 0:
                    time.sleep(wait)
                last_call = time.monotonic()
                try:
                    result[a:b] = _gemini_batch(api_key, model, batch, src_lang, lines[max(0, a - 3):a])
                    used.add(f"Gemini（{model}）")
                    done = True
                except GeminiFatal as e:
                    log(f"Gemini でエラー: {e}")
                    if not allow_free:
                        raise AppError("Gemini での翻訳に失敗しました。", str(e)) from e
                    log("以降は無料の翻訳ルートに切り替えます。")
                    use_gemini = False
                    break
                except GeminiRetryable as e:
                    tries += 1
                    if tries > 4:
                        log(f"Gemini で翻訳できませんでした: {e}")
                        if not allow_free:
                            raise AppError("Gemini での翻訳に失敗しました。", str(e)) from e
                        log("この部分は無料の翻訳ルートで翻訳します。")
                        break
                    delay = min(max(getattr(e, "delay", 0) or 0, 5 * tries), 65)
                    log(f"Gemini が混み合っています（{e}）。{delay:.0f} 秒待って再試行します…")
                    for _ in range(int(delay * 10)):
                        check_cancel(cancel)
                        time.sleep(0.1)
        if not done:
            out, name = _free_batch(batch, src_lang, log)
            result[a:b] = out
            used.add(name)
        frac = b / len(lines)
        elapsed = time.monotonic() - started
        progress(frac, elapsed * (1 - frac) / frac if frac > 0 else None)
    return result, "、".join(sorted(used)) or "なし"
