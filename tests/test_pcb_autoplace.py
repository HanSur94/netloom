#!/usr/bin/env python3
"""assert checks for the pcb_autoplace packing helper
(python3 tests/test_pcb_autoplace.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import pcb_autoplace as pa  # noqa: E402


def main():
    # exact fit: 3 of 4 slots used, boxes in input order at shelf coordinates
    placed, overflow = pa.pack_grid([(10, 10)] * 3, 21, 21, 1)
    assert overflow == []
    assert placed == [(0, 0, False), (11, 0, False), (0, 11, False)]

    # one box too many: 2x2 grid, the 5th overflows without advancing the row
    placed, overflow = pa.pack_grid([(10, 10)] * 5, 21, 21, 1)
    assert overflow == [4]
    assert placed[:4] == [(0, 0, False), (11, 0, False), (0, 11, False), (11, 11, False)]
    assert placed[4] is None

    # rotate 90 when only the rotated width fits (20x5 box in a 12-wide column)
    placed, overflow = pa.pack_grid([(20, 5)], 12, 50, 1)
    assert overflow == [] and placed == [(0, 0, True)]

    # rotation preferred over wrapping: 12x4 fits the leftover row slot as 4x12
    placed, overflow = pa.pack_grid([(20, 10), (12, 4)], 25, 50, 1)
    assert overflow == []
    assert placed[1] == (21, 0, True)

    # neither orientation fits even in a fresh row -> overflow
    placed, overflow = pa.pack_grid([(30, 20)], 10, 100, 1)
    assert placed == [None] and overflow == [0]

    # zero spacing packs flush
    placed, overflow = pa.pack_grid([(5, 5), (5, 5)], 10, 10, 0)
    assert overflow == [] and placed == [(0, 0, False), (5, 0, False)]
    # placed footprints block their area: parts pack around them
    placed, overflow = pa.pack_grid([(10, 10), (10, 10)], 21, 21, 1,
                                    blocked=[(11, 0, 10, 10)])
    assert overflow == []
    assert placed == [(0, 0, False), (0, 11, False)]
    # a blocked area can also make a box overflow entirely
    placed, overflow = pa.pack_grid([(10, 10)], 12, 15, 1,
                                    blocked=[(0, 0, 10, 10)])
    assert placed == [None] and overflow == [0]

    # needed_size: grow the height until the margin-inset area packs everything
    w, h = pa.needed_size([(10, 10)] * 5, 1, 1, 21, 21)
    assert w >= 21 and h >= 21
    placed, overflow = pa.pack_grid([(10, 10)] * 5, w - 2, h - 2, 1)
    assert overflow == []
    # a wide box forces the width past the current outline width
    w, h = pa.needed_size([(40, 30)], 1, 1, 21, 21)
    assert w >= 32 and h >= 42
    placed, overflow = pa.pack_grid([(40, 30)], w - 2, h - 2, 1)
    assert overflow == []
    print("PASS")


if __name__ == "__main__":
    main()
