"""view.3d: the agent looks at the assembled board in 3D.

`plan(doc, args)` is pure (no kicad-cli): it maps the arguments to the
`kicad-cli pcb render` camera arguments, the region in mm and the caption.
`view(path, arguments)` renders a scratch copy of the board whose 3D model
paths went through view_api_v1.resolve_models (the same rewrite as the GLB
export, otherwise older footprints lose their models) and returns the PNG.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
import view_common  # noqa: E402
import view_pcb  # noqa: E402
from view_common import ViewError  # noqa: E402

DEFAULT_SIZE = 1200
MAX_SIZE = view_common.MAX_SIZE            # 1600
DEFAULT_MARGIN = 3.0                       # mm around a part in a close-up
RENDER_TIMEOUT = 240                       # s

# preset -> (--side, --rotate); rotate is KiCad's "X,Y,Z" in degrees
PRESETS = {
    "top": ("top", None),
    "bottom": ("bottom", None),
    "iso front-left": ("top", "-45,0,-45"),
    "iso front-right": ("top", "-45,0,45"),
    "iso back-left": ("top", "-45,0,-135"),
    "iso back-right": ("top", "-45,0,135"),
}
ALIASES = {"front-left": "iso front-left", "front-right": "iso front-right",
           "back-left": "iso back-left", "back-right": "iso back-right"}
HIGHLIGHT_NOTE = ("highlight not applied: kicad-cli pcb render cannot highlight "
                  "parts or nets")


def _size(value):
    if value is None:
        return DEFAULT_SIZE
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ViewError("size must be a positive number of pixels, got %r" % (value,))
    if value <= 0:
        raise ViewError("size must be a positive number of pixels, got %r" % (value,))
    return min(int(value), MAX_SIZE)


def _g(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


def plan(doc, args):
    """-> dict(cli_args, region, caption, target, scale, highlight_applied,
    footprint_side); ViewError for a bad argument or an unknown name"""
    args = args or {}
    preset = args.get("preset")
    key = "top" if preset is None else str(preset).strip().lower().replace("_", "-")
    key = ALIASES.get(key, key.replace("iso-", "iso "))
    if key not in PRESETS:
        raise ViewError("unknown preset %r; presets: top, bottom, front-left, "
                        "front-right, back-left, back-right (iso corners)" % (preset,))
    size = _size(args.get("size"))
    margin = args.get("margin")
    if margin is None:
        margin = DEFAULT_MARGIN
    elif isinstance(margin, bool) or not isinstance(margin, (int, float)) or margin < 0:
        raise ViewError("margin must be 0 or more mm, got %r" % (margin,))
    highlight = args.get("highlight")
    if highlight is not None and not isinstance(highlight, (str, list)):
        raise ViewError("highlight must be a name or a list of names")

    geo = view_pcb.geometry(doc)
    board = tuple(geo["sheet"])
    side, rotate = PRESETS[key]
    reference = args.get("reference")
    fp_side = None
    if reference is not None:
        if not isinstance(reference, str) or reference.strip() not in geo["refs"]:
            raise ViewError("unknown reference %r on this board" % (reference,))
        reference = reference.strip()
        spec = {"kind": "ref", "name": reference}
        region = view_common.resolve_region(spec, margin, geo)
        box = tuple(region.box)
        fp = next(f for f in doc["footprints"] if f["ref"] == reference)
        fp_side = fp.get("side")
        if preset is None:
            side = "bottom" if fp_side == "B" else "top"
        target = "close-up of %s" % reference
    else:
        box = board
        target = "preset %s" % key

    width_mm, height_mm = box[2] - box[0], box[3] - box[1]
    long_mm = max(width_mm, height_mm)
    scale = size / long_mm
    w, h = max(1, round(width_mm * scale)), max(1, round(height_mm * scale))
    cli = ["--width", str(w), "--height", str(h), "--side", side]
    if rotate:
        cli += ["--rotate", rotate]
    if reference is not None:
        board_long = max(board[2] - board[0], board[3] - board[1])
        zoom = max(1.0, board_long / long_mm)
        # pivot: offset of the box centre from the board centre, in cm
        cx = (box[0] + box[2]) / 2 - (board[0] + board[2]) / 2
        cy = (box[1] + box[3]) / 2 - (board[1] + board[3]) / 2
        if side == "bottom":
            cx = -cx
        cli += ["--zoom", _g(zoom), "--pivot", "%s,%s,0" % (_g(cx / 10), _g(-cy / 10))]
    names = [highlight] if isinstance(highlight, str) else list(highlight or [])
    caption = "3D view of %s: %s, about %s px/mm, region %s,%s–%s,%s mm (approximate)" % (
        geo["name"], target, _g(scale), _g(box[0]), _g(box[1]), _g(box[2]), _g(box[3]))
    if names:
        caption += "; " + HIGHLIGHT_NOTE
    return {"cli_args": cli, "region": box, "caption": caption, "target": target,
            "scale": scale, "size": size, "highlight_applied": False,
            "highlight_note": HIGHLIGHT_NOTE if names else None}


# ---- rendering -------------------------------------------------------------- #

def _find_cli():
    try:
        return common.kicad_cli()
    except SystemExit:
        return None


def _run(cmd, timeout):
    """-> (returncode, output text); a missing binary or timeout is a ViewError"""
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ViewError("kicad-cli could not be run: %s" % exc)
    return proc.returncode, common.tail((proc.stdout or "") + "\n" + (proc.stderr or ""), 600)


def can_render():
    return _find_cli() is not None


def render(path, doc_plan):
    """-> PNG bytes of the planned view, rendered from a model-resolved scratch
    copy of the board at `path` (which is never modified)"""
    import view_api_v1
    cli = _find_cli()
    if not cli:
        raise ViewError("kicad-cli not found: install KiCad or set NETLOOM_KICAD_CLI; "
                        "no 3D image can be made")
    real = os.path.realpath(path)
    with open(real, encoding="utf-8") as fh:
        text = fh.read()
    scratch = common.scratch("view-3d")
    try:
        board_copy = os.path.join(scratch, os.path.basename(real))
        out = os.path.join(scratch, "view.png")
        with open(board_copy, "w", encoding="utf-8") as fh:
            fh.write(view_api_v1.resolve_models(text, os.path.dirname(real)))
        cmd = [cli, "pcb", "render", "--output", out] + doc_plan["cli_args"] + [board_copy]
        rc, output = _run(cmd, RENDER_TIMEOUT)
        if rc != 0:
            raise ViewError("kicad-cli pcb render failed (exit %s): %s" % (rc, output.strip()))
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            raise ViewError("kicad-cli pcb render produced no output file")
        with open(out, "rb") as fh:
            return fh.read()
    finally:
        common.cleanup(scratch)


def view(path, arguments):
    """the tool: a board file + arguments -> tool result with an image or an error"""
    from netloomcore.board.document import load_document
    try:
        doc, _ = load_document(path)
        doc_plan = plan(doc, arguments)
        png = render(path, doc_plan)
    except ViewError as exc:
        return {"ok": False, "error": str(exc)}
    extra = {"region_mm": [round(v, 3) for v in doc_plan["region"]],
             "highlight_applied": False}
    return view_common.image_result(png, doc_plan["caption"], **extra)
