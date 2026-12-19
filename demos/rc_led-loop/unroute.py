#!/usr/bin/env python3
"""Strip all tracks + vias from a board in place (demo: routing from a bare board)."""
import sys
import pcbnew

path = sys.argv[1]
board = pcbnew.LoadBoard(path)
tracks = list(board.GetTracks())
remove = getattr(board, "Remove", None) or getattr(board, "Delete")
for item in tracks:
    remove(item)
pcbnew.SaveBoard(path, board)
left = len(list(pcbnew.LoadBoard(path).GetTracks()))
print("removed %d track/via items, %d left" % (len(tracks), left))
sys.exit(0 if left == 0 else 1)
