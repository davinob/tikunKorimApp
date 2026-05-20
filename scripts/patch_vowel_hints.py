#!/usr/bin/env python3
"""Patch torah.json with vowel pronunciation hints from MAM + dikduk rules.

Kamatz katan (kk)
=================
Source: Miqra al pi ha-Mesorah (MAM-simple), CC BY-SA 4.0.
For each word, align tikun `f` text against the matching MAM verse word.
Where MAM has U+05C7 (qamats qatan) on a letter and tikun has U+05B8
(kamatz), stamp that 0-based consonant index on the token as::

    "kk": [0, 2]

The renderer wraps only that vowel mark (bigger + bold).

Sheva na (sn)
=============
MAM does NOT encode vocal sheva systematically (same U+05B0 as silent
sheva). We apply tightened Bachur-style rules on the tikun `f` text
(לא למנר at word start; never on יהוה or יְה…) and stamp::

    "sn": [1, 3]

These are best-effort; kamatz katan from MAM is authoritative for this
edition. Re-run after changing torah.json from tikunkorim.

Usage::

    python3 scripts/patch_vowel_hints.py

Caches MAM-simple JSON under scripts/_cache_mam_simple/.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "assets" / "html" / "data" / "torah.json"
JS_SHIM = ROOT / "assets" / "html" / "data" / "torah.js"
CACHE = Path(__file__).resolve().parent / "_cache_mam_simple"

MAM_BASE = (
    "https://raw.githubusercontent.com/bdenckla/MAM-simple/main/json-vtrad-mam"
)

# tikun sefer Hebrew name -> MAM-simple filename + OSIS book prefix
TORAH_BOOKS = [
    ("בראשית", "Gen.json", "Gen"),
    ("שמות", "Exod.json", "Exod"),
    ("ויקרא", "Lev.json", "Lev"),
    ("במדבר", "Num.json", "Num"),
    ("דברים", "Deut.json", "Deut"),
]

NIKUD_TAAM_RE = re.compile(r"[\u0591-\u05BD\u05BF\u05C1-\u05C7]")
LETTER_RE = re.compile(r"[\u05D0-\u05EA]")
KAMATZ = "\u05B8"
QAMATS_QATAN = "\u05C7"
SHEVA = "\u05B0"
DAGESH = "\u05BC"
PUNCT_ONLY = {"\u05C0"}
HATAF = {"\u05B1", "\u05B2", "\u05B3"}
# Word-initial sheva na under these (Bachur + פ). י included; יְה… and
# יהוה are excluded separately below.
SHEVA_NA_START = set("יפלמנר")
# Never mark sheva na under these at word start (→ hataf in modern text).
SHEVA_NA_NEVER_START = set("אהחע")
# Whole-word consonant strings that must never get sn (tikun tradition).
SHEVA_NA_NEVER_WORDS = frozenset({"יהוה"})


def _fetch_mam(fname: str) -> dict:
    dest = CACHE / fname
    if not dest.exists() or dest.stat().st_size < 1000:
        CACHE.mkdir(parents=True, exist_ok=True)
        url = f"{MAM_BASE}/{fname}"
        print(f"  downloading {url} ...", file=sys.stderr)
        env = os.environ.copy()
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env.pop(k, None)
        req = urllib.request.Request(url, headers={"User-Agent": "tikunKorimApp/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            dest.write_bytes(resp.read())
    return json.loads(dest.read_text(encoding="utf-8"))


WORD_BREAKING_TYPES = {"lp-paseq", "lp-legarmeih", "lp-implicit-maqaf"}
WORD_WRAPPING_TYPES = {
    "slh-word", "kq", "kq-trivial", "kq-k", "kq-q",
    "kethiv-without-qere", "qere-without-kethiv",
    "letter-small", "letter-large", "letter-hung",
    "scrdfftar", "sdt-target", "sdt-note",
}


def _gather_text(node) -> str:
    if isinstance(node, dict):
        if "text" in node:
            return node["text"]
        if node.get("contents"):
            return "".join(_gather_text(c) for c in node["contents"])
        return ""
    if isinstance(node, list):
        return "".join(_gather_text(c) for c in node)
    if isinstance(node, str):
        return node
    return ""


def _flatten_verse(verse_node: dict) -> str:
    out_parts: list[str] = []
    for c in verse_node.get("contents", []):
        if not isinstance(c, dict):
            continue
        t = c.get("type")
        if t == "text":
            out_parts.append(c.get("text", ""))
        elif t in WORD_BREAKING_TYPES:
            out_parts.append(" ")
        elif t in WORD_WRAPPING_TYPES:
            out_parts.append(_gather_text(c))
        elif "text" in c:
            out_parts.append(c["text"])
        elif c.get("contents"):
            out_parts.append(_gather_text(c))
    return re.sub(r"\s+", " ", "".join(out_parts)).strip()


def load_mam_book(osis_prefix: str, mam_root: dict) -> dict[tuple[int, int], str]:
    """{(chapter, verse): pointed verse text}."""
    out: dict[tuple[int, int], str] = {}

    def walk(node, ch: int | None = None) -> None:
        if isinstance(node, dict):
            t = node.get("type")
            if t == "chapter":
                m = re.search(r"\.(\d+)$", node.get("osisID", ""))
                ch_local = int(m.group(1)) if m else ch
                for c in node.get("contents", []):
                    walk(c, ch_local)
                return
            if t == "verse":
                oid = node.get("osisID", "")
                if not oid.startswith(osis_prefix + "."):
                    return
                m = re.search(r"\.(\d+)\.(\d+)$", oid)
                if not m:
                    return
                ch_v, vs_v = int(m.group(1)), int(m.group(2))
                if "text" in node:
                    out[(ch_v, vs_v)] = node["text"]
                else:
                    out[(ch_v, vs_v)] = _flatten_verse(node)
                return
            for v in node.values():
                walk(v, ch)
        elif isinstance(node, list):
            for v in node:
                walk(v, ch)

    walk(mam_root)
    return out


def consonants(s: str) -> str:
    return "".join(LETTER_RE.findall(unicodedata.normalize("NFC", s)))


def split_letter_runs(s: str) -> list[tuple[str, str]]:
    s = unicodedata.normalize("NFC", s)
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(s):
        c = s[i]
        if LETTER_RE.match(c):
            j = i + 1
            while j < len(s) and NIKUD_TAAM_RE.match(s[j]):
                j += 1
            out.append((c, s[i + 1 : j]))
            i = j
        else:
            i += 1
    return out


def kamatz_katan_indices(tikun_form: str, mam_form: str) -> list[int]:
    t_letters = split_letter_runs(tikun_form)
    m_letters = split_letter_runs(mam_form)
    if len(t_letters) != len(m_letters):
        return []
    if consonants(tikun_form) != consonants(mam_form):
        return []
    out: list[int] = []
    for i, ((_, tm), (_, mm)) in enumerate(zip(t_letters, m_letters)):
        if QAMATS_QATAN in mm and KAMATZ in tm:
            out.append(i)
    return out


def sheva_na_indices(form: str) -> list[int]:
    """Conservative sheva-na rules on tikun pointed text (not MAM)."""
    if consonants(form) in SHEVA_NA_NEVER_WORDS:
        return []
    runs = split_letter_runs(form)
    if not runs:
        return []
    out: list[int] = []

    def has_sheva(marks: str) -> bool:
        return SHEVA in marks and not (HATAF & set(marks))

    def has_dagesh(marks: str) -> bool:
        return DAGESH in marks

    for i, (cons, marks) in enumerate(runs):
        if not has_sheva(marks):
            continue
        # יְה… (incl. יְהוָה and …לְיְהוָה): sheva under yod is silent in tikun.
        if cons == "\u05D9" and i + 1 < len(runs) and runs[i + 1][0] == "\u05D4":
            continue
        # Two shevas: the second is na.
        if i > 0 and has_sheva(runs[i - 1][1]):
            out.append(i)
            continue
        # Sheva under a letter that also carries dagesh (mobile sheva).
        if has_dagesh(marks):
            out.append(i)
            continue
        # Word-initial sheva under י פ ל מ נ ר (not א ה ח ע).
        if i == 0 and cons in SHEVA_NA_START and cons not in SHEVA_NA_NEVER_START:
            out.append(i)
            continue
    return out


def split_mam_words(verse_text: str) -> list[str]:
    return [w for w in re.split(r"\s+", verse_text.strip()) if w]


def join_tikun_words(words: list[dict]) -> list[tuple[str, list[int]]]:
    """(joined_form, token_indices) respecting maqaf mq=1."""
    joined: list[tuple[str, list[int]]] = []
    i = 0
    while i < len(words):
        form = words[i].get("f") or words[i].get("s") or ""
        idxs = [i]
        while i + 1 < len(words) and words[i].get("mq"):
            i += 1
            idxs.append(i)
            nxt = words[i].get("f") or words[i].get("s") or ""
            form = form + "\u05BE" + nxt
        joined.append((form, idxs))
        i += 1
    return joined


def patch() -> None:
    with DATA.open(encoding="utf-8") as fh:
        data = json.load(fh)
    tokens = data["tokens"]

    # Load all MAM books
    mam_by_sefer: dict[str, dict[tuple[int, int], str]] = {}
    for sefer_he, fname, osis in TORAH_BOOKS:
        print(f"Loading MAM {fname} ...", file=sys.stderr)
        mam_by_sefer[sefer_he] = load_mam_book(osis, _fetch_mam(fname))

    cur_sefer: str | None = None
    cur_ch = 0
    cur_vs = 0
    verse_word_idxs: list[int] = []

    stats = {
        "words_kk": 0,
        "words_sn": 0,
        "marks_kk": 0,
        "marks_sn": 0,
        "verses_skip": 0,
        "verses_ok": 0,
    }

    def flush_verse() -> None:
        nonlocal verse_word_idxs
        if not cur_sefer or not verse_word_idxs:
            verse_word_idxs = []
            return
        mam_verse = mam_by_sefer.get(cur_sefer, {}).get((cur_ch, cur_vs))
        word_gi = verse_word_idxs
        words = [tokens[i] for i in word_gi]
        verse_word_idxs = []
        if not mam_verse:
            return

        # Drop paseq-only tokens for alignment
        align_words = []
        align_gi: list[int] = []
        for wi in range(len(words)):
            form = words[wi].get("f") or words[wi].get("s") or ""
            stripped = re.sub(r"[\u0591-\u05BD\u05BF\u05C1\u05C7]", "", form)
            if stripped in PUNCT_ONLY:
                continue
            align_words.append(words[wi])
            align_gi.append(word_gi[wi])

        mam_words = split_mam_words(mam_verse)
        tikun_joined = join_tikun_words(align_words)

        if len(tikun_joined) != len(mam_words):
            stats["verses_skip"] += 1
            # Still apply sheva-na rules per word without MAM kk alignment
            for tok_i in align_gi:
                form = tokens[tok_i].get("f") or ""
                sn = sheva_na_indices(form)
                if sn:
                    tokens[tok_i]["sn"] = sn
                    stats["words_sn"] += 1
                    stats["marks_sn"] += len(sn)
                else:
                    tokens[tok_i].pop("sn", None)
                tokens[tok_i].pop("kk", None)
            return

        stats["verses_ok"] += 1
        for (tform, idxs), mform in zip(tikun_joined, mam_words):
            tok_i = align_gi[idxs[0]]
            # For maqaf pairs, hints live on the first token; indices are
            # relative to the joined form (same letter numbering).
            kk = kamatz_katan_indices(tform, mform)
            sn = sheva_na_indices(tform)
            if kk:
                tokens[tok_i]["kk"] = kk
                stats["words_kk"] += 1
                stats["marks_kk"] += len(kk)
            else:
                tokens[tok_i].pop("kk", None)
            if sn:
                tokens[tok_i]["sn"] = sn
                stats["words_sn"] += 1
                stats["marks_sn"] += len(sn)
            else:
                tokens[tok_i].pop("sn", None)
            # Clear hints on maqaf continuation tokens
            for j in idxs[1:]:
                ti = align_gi[j]
                tokens[ti].pop("kk", None)
                tokens[ti].pop("sn", None)

    for ti, t in enumerate(tokens):
        k = t.get("k")
        if k == "sefer":
            cur_sefer = t.get("heb")
            continue
        if k == "chapter":
            flush_verse()
            cur_ch = t["num"]
            continue
        if k == "verse":
            flush_verse()
            cur_vs = t["num"]
            verse_word_idxs = []
            continue
        if k == "w":
            verse_word_idxs.append(ti)

    flush_verse()

    kk_in_memory = sum(1 for t in tokens if "kk" in t)
    if kk_in_memory != stats["words_kk"]:
        print(
            f"  WARN: kk count mismatch memory={kk_in_memory} stats={stats['words_kk']}",
            file=sys.stderr,
        )

    with DATA.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))

    if JS_SHIM.exists():
        JS_SHIM.write_text(
            "window.__TORAH_DATA__ = " + DATA.read_text(encoding="utf-8") + ";\n",
            encoding="utf-8",
        )

    print("\nPatch complete:", file=sys.stderr)
    for key, val in stats.items():
        print(f"  {key}: {val}", file=sys.stderr)


def main() -> int:
    patch()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
