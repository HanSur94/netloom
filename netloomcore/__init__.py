"""netloomcore - the v6 design model (docs/design/netloom-v6-architecture.md).

Stdlib-only domain package: loads KiCad files losslessly, resolves what views
and agents need (graphics, pins, connectivity) and, from phase 2 on, applies
undoable edit commands. kicad-cli stays the verification authority.
"""
