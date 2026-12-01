"""字幕データと SRT の書き出し。"""

from __future__ import annotations

import re as _re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Sub:
    start: float  # 秒
    end: float  # 秒
    text: str  # 原文（文字起こし結果）
    ja: str = ""  # 日本語訳


def fmt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(subs: list[Sub], use_ja: bool = True) -> str:
    blocks = []
    n = 0
    for sub in subs:
        text = (sub.ja if use_ja else sub.text).strip()
        if not text:
            continue
        n += 1
        blocks.append(f"{n}\n{fmt_time(sub.start)} --> {fmt_time(sub.end)}\n{text}\n")
    return "\n".join(blocks)


def write_srt(path: Path, subs: list[Sub], use_ja: bool = True) -> None:
    # BOM なし UTF-8・改行は CRLF（Windows の再生ソフトでも確実に読めるように）
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(to_srt(subs, use_ja))


def fmt_clock(sec: float) -> str:
    """進捗表示用の 'H:MM:SS' / 'M:SS'。"""
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ---- 読み込み ---------------------------------------------------------------

_TIME_RE = _re.compile(
    r"(\d{1,2}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
)
_TAG_RE = _re.compile(r"<[^>]+>|\{\\[^}]*\}")


def _secs(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def read_text_any(path: Path) -> str:
    """UTF-8 / UTF-16 / Shift_JIS などの字幕ファイルを文字化けなく読む。"""
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp932", "euc_jp", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_srt(text: str) -> list[Sub]:
    """SRT の文字列を字幕のリストにする（番号の欠け・書式の揺れにも耐える）。"""
    subs: list[Sub] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        m = _TIME_RE.search(lines[i])
        if not m:
            i += 1
            continue
        start = _secs(*m.groups()[:4])
        end = _secs(*m.groups()[4:])
        i += 1
        body = []
        while i < len(lines) and lines[i].strip():
            if _TIME_RE.search(lines[i]):
                break
            body.append(lines[i])
            i += 1
        # 次の番号行を本文に含めないよう、末尾が数字だけで次が時刻行なら除く
        if body and body[-1].strip().isdigit() and i < len(lines) and _TIME_RE.search(lines[i]):
            body.pop()
        content = _TAG_RE.sub("", "\n".join(b.strip() for b in body)).strip()
        if content:
            subs.append(Sub(start=start, end=max(end, start + 0.1), text=content))
    return subs


def load_srt(path: Path) -> list[Sub]:
    return parse_srt(read_text_any(path))


def looks_japanese(subs: list[Sub]) -> bool:
    """字幕の大半がかな（ひらがな・カタカナ）を含むなら日本語とみなす。"""
    sample = [s.text for s in subs[:200]]
    if not sample:
        return False
    kana = sum(1 for t in sample if _re.search(r"[぀-ヿ]", t))
    return kana / len(sample) >= 0.5
