"""Differential-pair candidates from net names.

Pure: a list of net names in, a list of pairs out. A pair is two nets whose
names differ only by a polarity suffix, matched case-insensitively:

    X_P / X_N     then    A+ / A-     then    XP / XN

A net takes part in at most one pair; the earlier suffix style wins. A hierarchical
path in front of the name stays part of the base ("/sub/CLK_P" -> "/sub/CLK").
"""

# (positive suffix, negative suffix), in priority order
STYLES = (("_p", "_n"), ("+", "-"), ("p", "n"))


def detect(names):
    """[{base, positive, negative}] sorted by base; the names are reported as given."""
    unique = sorted({str(n) for n in names or [] if n})
    taken = set()
    out = []
    for pos_suf, neg_suf in STYLES:
        by_key = {}
        for name in unique:
            low = name.lower()
            for role, suf in (("positive", pos_suf), ("negative", neg_suf)):
                if name in taken or not low.endswith(suf) or len(name) == len(suf):
                    continue
                by_key.setdefault(low[:-len(suf)], {}).setdefault(role, name)
        for key in sorted(by_key):
            row = by_key[key]
            if "positive" not in row or "negative" not in row:
                continue
            pos, neg = row["positive"], row["negative"]
            taken.update((pos, neg))
            out.append({"base": pos[:len(key)], "positive": pos, "negative": neg})
    out.sort(key=lambda p: (p["base"], p["positive"]))
    return out
