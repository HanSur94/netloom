"""The one definition of which Gerber layers a board gets.

Used by kicad_fab.py (the fab dialog) and agent_core._export_fab. kicad-cli plots
exactly what it is told, so a list that forgot In1.Cu would ship a 4-layer board
with two copper layers and no error; and plotting every layer would put User_*,
Eco, Comments, Drawings, Margin, adhesive, courtyard and Fab layers in the ZIP.
"""

import re

STD_LAYERS = ("F.Paste", "B.Paste", "F.SilkS", "B.SilkS",
              "F.Mask", "B.Mask", "Edge.Cuts")


def inner_layers(board_path):
    """The inner copper layers a board defines, in order (In1.Cu, In2.Cu, ...)."""
    with open(board_path, encoding="utf-8", errors="replace") as fh:
        text = fh.read(40000)
    return sorted(set(re.findall(r'"(In\d+\.Cu)"', text)),
                  key=lambda n: int(n[2:-3]))


def fab_layers(board_path):
    """Comma list for `kicad-cli pcb export gerbers --layers`: copper (inner
    layers included) plus paste, silkscreen, mask and Edge.Cuts."""
    inner = inner_layers(board_path)
    return ",".join(["F.Cu"] + inner + ["B.Cu"] + list(STD_LAYERS))
