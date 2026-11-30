# -*- coding: utf-8 -*-
"""Build a compact offline English IPA dictionary for the gloss blocks.

Source: IPA Dict (open-dict-data/ipa-dict), https://github.com/open-dict-data/ipa-dict

LICENSING (important -- read NOTICE.md before redistributing the output):
  * The upstream repo is MIT, BUT its Credits section states that third-party
    datasets keep their own licenses.
  * en_UK (British, the default here) is "derived from ipacards by @leoboiko",
    licensed GPL-3.0. The generated data is therefore a GPL-3.0 derivative and
    MUST NOT be redistributed inside an MIT-licensed project. Private local use
    is fine.
  * en_US (via --us) is based on cmudict-ipa by @lingz with stress markers from
    syllabify by @kylebgorman, licensed MIT -- safe to redistribute.

    python ipa_builder.py          # en_UK, GPL-3.0, private local use only
    python ipa_builder.py --us     # en_US, MIT, redistribution-safe

This repository does NOT ship data/en_ipa.json.gz. The app itself needs NO
network: it only reads that file if present, and an absent file simply disables
the IPA tags. Run this only when refreshing the pronunciation data.
"""
import gzip
import json
import os
import re
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "data", "en_ipa.json.gz")
DATA_SETS = {
    "en_UK": ("https://raw.githubusercontent.com/open-dict-data/ipa-dict/"
              "master/data/en_UK.txt",
              "IPA Dict en_UK (open-dict-data/ipa-dict), derived from ipacards "
              "by @leoboiko, GPL-3.0 -- private local use only"),
    "en_US": ("https://raw.githubusercontent.com/open-dict-data/ipa-dict/"
              "master/data/en_US.txt",
              "IPA Dict en_US (open-dict-data/ipa-dict), based on cmudict-ipa "
              "by @lingz / syllabify by @kylebgorman, MIT"),
}

# The upstream data places the stress mark AFTER the onset consonant cluster
# ("k\u02c8\u0251\u02d0", "d\u026az\u02c8a\u026an"). Standard IPA puts it BEFORE the
# syllable onset, so move it in front of the preceding consonant run.
_ONSET = "pbtdkgfv\u03b8\u00f0sz\u0283\u0292mn\u014blrwjh"
STRESS_RE = re.compile("([" + _ONSET + "]+)([\u02c8\u02cc])")

# A few narrow allophones from the source are replaced with the familiar
# broad/DJ-style symbols used in Chinese English textbooks.
SUBST = {
    "\u0250": "\u0259",   # turned-a  -> schwa (word-final weak vowel)
    "\u0279": "r",        # turned-r  -> r
    "\u026b": "l",        # dark l    -> l
}


def normalize(raw):
    """Take the first variant of '/a/, /b/' and return a clean IPA string."""
    s = raw.strip().strip("/").split(",")[0].strip().strip("/").strip()
    if not s:
        return ""
    s = "".join(SUBST.get(ch, ch) for ch in s)
    s = STRESS_RE.sub(r"\2\1", s)   # kˈɑː -> ˈkɑː ; dɪzˈaɪn -> dɪˈzaɪn
    return s.strip()


def main():
    dataset = "en_US" if "--us" in sys.argv else "en_UK"
    URL, source_note = DATA_SETS[dataset]
    RAW = os.path.join(BASE, "data", "_%s_raw.txt" % dataset)
    if not os.path.exists(RAW):
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(RAW, "wb") as f:
            f.write(r.read())

    ipa = {}
    with open(RAW, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2 or not parts[1].strip():
                continue
            word = parts[0].strip().lower()
            val = normalize(parts[1])
            if word and val:
                ipa.setdefault(word, val)

    payload = {
        "source": source_note + ", broad/standardised",
        "count": len(ipa),
        "ipa": ipa,
    }
    with gzip.open(OUT, "wb", compresslevel=9) as f:
        f.write(json.dumps(payload, ensure_ascii=False,
                           separators=(",", ":")).encode("utf-8"))
    print("dataset:", dataset, "| entries:", len(ipa),
          "| output:", OUT, os.path.getsize(OUT), "bytes")
    if dataset == "en_UK":
        print("NOTE: this output is a GPL-3.0 derivative; private local use only.\n"
              "      Use --us (MIT) if you intend to redistribute it.")
    for w in ("car", "automobile", "bus", "design", "plan", "battery",
              "performance", "electric", "cell", "function", "behavior",
              "behaviour", "to", "the"):
        print("  %-12s /%s/" % (w, ipa.get(w, "?")))


if __name__ == "__main__":
    main()
