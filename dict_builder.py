# -*- coding: utf-8 -*-
"""Build a compact offline Chinese->English dictionary from CC-CEDICT.

Source: CC-CEDICT (https://www.mdbg.net/chinese/dictionary?page=cedict)
License: Creative Commons Attribution-ShareAlike 4.0 International.
Attribution is kept in the generated data file header and in the main app About box.
Run this only when refreshing the dictionary. The app itself needs no network.
"""
import gzip
import json
import os
import re
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "data", "cedict.zip")
OUT = os.path.join(BASE, "data", "cedict.json.gz")

POS_MAP = {
    "n": "n.", "v": "v.", "vt": "vt.", "vi": "vi.", "adj": "adj.",
    "adv": "adv.", "pron": "pron.", "prep": "prep.", "conj": "conj.",
    "int": "int.", "interj": "int.", "cls": "cls.", "m": "cls.",
    "abbr": "abbr.", "surname": "surname", "name": "n.", "phrase": "phrase",
}
LINE_RE = re.compile(r"^(\S+)\s+(\S+)\s+\[([^\]]*)\]\s+/(.*)/$")
HAN = re.compile(r"[\u3400-\u9fff]")


def clean_def(text):
    s = text.strip()
    pos = ""
    m = re.match(r"^\(([^)]{1,12})\)\s*", s)
    if m:
        pos = m.group(1)
        s = s[m.end():]
    else:
        m = re.match(r"^([A-Za-z]{1,8})[.:]\s*", s)
        if m:
            pos = m.group(1)
            s = s[m.end():]
    s = s.strip().strip(";").strip()
    if not s:
        return None
    pos = POS_MAP.get(pos.lower(), pos)
    return (pos + " " + s).strip() if pos else s


def main():
    with zipfile.ZipFile(SRC) as z:
        raw = z.read("cedict_ts.u8").decode("utf-8")

    words = {}
    aliases = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        trad, simp, pinyin, defs = m.groups()
        if len(simp) > 16 or not HAN.search(simp):
            continue
        senses = []
        for part in defs.split("/"):
            c = clean_def(part)
            if c and c not in senses:
                senses.append(c)
            if len(senses) >= 4:
                break
        if not senses:
            continue
        rec = words.setdefault(simp, {"p": pinyin, "d": []})
        for s in senses:
            if s not in rec["d"]:
                rec["d"].append(s)
            if len(rec["d"]) >= 5:
                break
        if trad != simp and trad not in words:
            aliases[trad] = simp

    for trad, simp in aliases.items():
        if trad not in words and simp in words:
            words[trad] = words[simp]

    payload = {
        "source": "CC-CEDICT 2026-11-23, CC BY-SA 4.0, https://www.mdbg.net",
        "maxlen": max((len(w) for w in words), default=1),
        "words": words,
    }
    with gzip.open(OUT, "wb", compresslevel=9) as f:
        f.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    print("entries:", len(words), "maxlen:", payload["maxlen"])
    print("output:", OUT, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
