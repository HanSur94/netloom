"""JLCPCB fab-minimum rules for the project's .kicad_dru.

Choosing a jlcpcb-* preset in Board Setup writes minimum hole, annular ring and
slot width rules into the project's .kicad_dru, so KiCad's DRC (and the fab
panel) reports geometry the fab cannot make as ordinary errors. The block sits
between two marker comments and every rule carries the NAME_PREFIX, so it is
replaced as a whole and nothing outside it is ever touched.
"""
import os
import re

URL = "https://jlcpcb.com/capabilities/pcb-capabilities"
NAME_PREFIX = "netloom-fab-"
BEGIN = "# >>> netloom fab rules (generated, replaced when a fab preset is applied)"
END = "# <<< netloom fab rules"
VERSION_HEADER = "(version 1)\n"

# mm per preset: min drill, min annular ring, min slot width; "read" is the month
# the figures were taken from the capability page.
LIMITS = {
    "jlcpcb-2l": {"drill": 0.3, "ring": 0.13, "slot": 0.5, "read": "2026-11"},
    "jlcpcb-4l": {"drill": 0.2, "ring": 0.13, "slot": 0.5, "read": "2026-11"},
    "jlcpcb-6l": {"drill": 0.2, "ring": 0.13, "slot": 0.5, "read": "2026-12"},
}

_BLOCK_RE = re.compile(r"^%s.*?^%s[^\n]*\n?" % (re.escape(BEGIN), re.escape(END)),
                       re.S | re.M)


def rules_text(preset):
    """The marked rule block for a preset, or None for a preset that is not JLCPCB's."""
    lim = LIMITS.get(preset)
    if lim is None:
        return None
    return (
        "%s\n"
        "# Preset %s. Source: %s (read %s)\n"
        "(rule \"%shole-size\"\n"
        "  (constraint hole_size (min %gmm))\n"
        "  (condition \"A.Type == 'Via' || A.Type == 'Pad'\")\n"
        "  (severity error))\n"
        "(rule \"%sannular-ring\"\n"
        "  (constraint annular_width (min %gmm))\n"
        "  (condition \"A.Type == 'Via' || A.Type == 'Pad'\")\n"
        "  (severity error))\n"
        "(rule \"%sslot-width\"\n"
        "  (constraint hole_size (min %gmm))\n"
        "  (condition \"A.Type == 'Pad' && A.Hole_Size_X != A.Hole_Size_Y\")\n"
        "  (severity error))\n"
        "%s\n" % (BEGIN, preset, URL, lim["read"],
                  NAME_PREFIX, lim["drill"], NAME_PREFIX, lim["ring"],
                  NAME_PREFIX, lim["slot"], END))


def merge(existing, block):
    """`existing` .kicad_dru text with its old fab block replaced by `block` (appended if none)."""
    text = existing or ""
    if not text.strip():
        return VERSION_HEADER + block
    if _BLOCK_RE.search(text):
        return _BLOCK_RE.sub(lambda _m: block, text, count=1)
    return text.rstrip("\n") + "\n\n" + block


def dru_path(pcb_path):
    """The project's .kicad_dru: same name as the board, else the only one in its folder."""
    base = os.path.splitext(pcb_path)[0] + ".kicad_dru"
    if os.path.isfile(base):
        return base
    folder = os.path.dirname(pcb_path)
    hits = sorted(f for f in os.listdir(folder or ".") if f.endswith(".kicad_dru"))
    return os.path.join(folder, hits[0]) if len(hits) == 1 else base


def apply_preset(pcb_path, preset):
    """Write the preset's fab rules into the project's .kicad_dru. -> True when the file changed."""
    block = rules_text(preset)
    if block is None:
        return False
    path = dru_path(pcb_path)
    old = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
    new = merge(old, block)
    if new == old:
        return False
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(new)
    return True
