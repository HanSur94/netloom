"""Netloom's marked differential-pair rules inside <board>.kicad_dru.

A confirmed pair is one rule block, introduced by a marker comment line:

    # netloom-diff-pair: USB_D
    (rule "netloom diff pair USB_D"
      (condition "A.inDiffPair('USB_D')")
      (constraint diff_pair_gap (opt 0.25mm))
      (constraint diff_pair_uncoupled (max 5mm))
      (constraint skew (max 0.5mm)))

Only blocks with that marker are ours. Everything else in the file (user rules,
comments, formatting) is left byte for byte; an unmarked rule is never replaced
or removed, whatever its name. The file is the only store of confirmed pairs.
"""

import re

HEADER = "(version 1)\n"
MARK = "# netloom-diff-pair:"
_MARK_RE = re.compile(r"^# netloom-diff-pair:[ \t]*(\S+)[ \t]*\r?\n(?=[ \t]*\(rule[\s(\"])", re.M)
_NUM = r"([0-9]+(?:\.[0-9]+)?)mm"
_GAP_RE = re.compile(r"\(constraint\s+diff_pair_gap\s+\((?:opt|min)\s+" + _NUM)
_UNC_RE = re.compile(r"\(constraint\s+diff_pair_uncoupled\s+\(max\s+" + _NUM)
_SKEW_RE = re.compile(r"\(constraint\s+skew\s+\(max\s+" + _NUM)
_BAD_BASE = re.compile(r"[\s\"'\\\x00-\x1f]")


def check_base(base):
    """True when `base` can be written into a rule condition and a marker line."""
    return isinstance(base, str) and bool(base) and len(base) <= 120 and not _BAD_BASE.search(base)


def kicad_base(positive, negative):
    """The base KiCad itself derives for the nets (DRC_ENGINE::MatchDpSuffix), or None.

    KiCad strips one trailing '+'/'-' or upper-case 'P'/'N', so CLK_P / CLK_N
    pair as 'CLK_', and lower-case clk_p / clk_n not at all.
    """
    for plus, minus in (("+", "-"), ("P", "N")):
        if (len(positive) > 1 and positive[-1] == plus and negative[-1:] == minus
                and positive[:-1] == negative[:-1]):
            return positive[:-1]
    return None


def _mm(value):
    return ("%.6f" % value).rstrip("0").rstrip(".") + "mm"


def render(pair):
    """The marked block (marker line + rule + newline) of {base, gap, uncoupled_max, skew_max}."""
    base = pair["base"]
    match = pair.get("kicad_base", base)    # what KiCad's inDiffPair() compares; `base` is Netloom's key
    return ("%s %s\n"
            "(rule \"netloom diff pair %s\"\n"
            "\t(condition \"A.inDiffPair('%s')\")\n"
            "\t(constraint diff_pair_gap (opt %s))\n"
            "\t(constraint diff_pair_uncoupled (max %s))\n"
            "\t(constraint skew (max %s)))\n"
            % (MARK, base, base, match, _mm(pair["gap"]), _mm(pair["uncoupled_max"]),
               _mm(pair["skew_max"])))


def _rule_end(text, start):
    """Index just past the closing paren of the form that opens at `start`, or None."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def blocks(text):
    """[(start, end, base)] of the marked blocks, in file order; end includes the newline."""
    out = []
    pos = 0
    while True:
        m = _MARK_RE.search(text, pos)
        if not m:
            return out
        open_at = text.index("(rule", m.end())
        close = _rule_end(text, open_at)
        if close is None:
            return out
        end = close
        if text[end:end + 2] == "\r\n":
            end += 2
        elif text[end:end + 1] == "\n":
            end += 1
        out.append((m.start(), end, m.group(1)))
        pos = end


def strip(text):
    """The file without Netloom's marked blocks (what the clearance resolver reads)."""
    for start, end, _base in reversed(blocks(text)):
        text = text[:start] + text[end:]
    return text


def read(text):
    """[{base, gap, uncoupled_max, skew_max}] of the marked blocks (None for a missing value)."""
    out, seen = [], set()
    for start, end, base in blocks(text):
        if base in seen:
            continue
        seen.add(base)
        block = text[start:end]
        row = {"base": base}
        for key, rx in (("gap", _GAP_RE), ("uncoupled_max", _UNC_RE), ("skew_max", _SKEW_RE)):
            m = rx.search(block)
            row[key] = float(m.group(1)) if m else None
        out.append(row)
    return out


def rewrite(text, pairs):
    """`text` with exactly one marked block per pair in `pairs`; the rest untouched.

    Existing blocks of a kept pair are replaced in place, blocks of pairs that are
    gone (and repeated blocks) are removed, new pairs are appended at the end.
    """
    want = {p["base"]: p for p in pairs}
    done = set()
    pieces, pos = [], 0
    for start, end, base in blocks(text):
        pieces.append(text[pos:start])
        if base in want and base not in done:
            pieces.append(render(want[base]))
            done.add(base)
        pos = end
    pieces.append(text[pos:])
    out = "".join(pieces)
    new = [render(p) for p in pairs if p["base"] not in done]
    if new:
        if out and not out.endswith("\n"):
            out += "\n"
        if out and not out.endswith("\n\n"):
            out += "\n"
        out += "".join(new)
    return out
