"""Empty design files for a new project.

A project folder without a schematic gives every tool "no sch design file",
and neither the viewer nor the agent could create one. This module writes the
smallest files KiCad opens without a complaint:

    <name>.kicad_pro   project file (KiCad fills in its defaults on first save)
    <name>.kicad_sch   empty A4 sheet
    <name>.kicad_pcb   empty two-layer board
    sym-lib-table      the stock libraries a schematic uses, added on demand

Nothing here overwrites: a file that exists is left alone.
"""

import json
import os
import re
import sys
import uuid

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from netloomcore import library  # noqa: E402

NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
KINDS = ("sch", "pcb")

SCH = """(kicad_sch
	(version 20250114)
	(generator "eeschema")
	(generator_version "9.0")
	(uuid "%s")
	(paper "A4")
	(lib_symbols)
	(sheet_instances
		(path "/"
			(page "1")
		)
	)
	(embedded_fonts no)
)
"""

PCB = """(kicad_pcb
	(version 20241229)
	(generator "pcbnew")
	(generator_version "9.0")
	(general
		(thickness 1.6)
		(legacy_teardrops no)
	)
	(paper "A4")
	(layers
		(0 "F.Cu" signal)
		(2 "B.Cu" signal)
		(9 "F.Adhes" user "F.Adhesive")
		(11 "B.Adhes" user "B.Adhesive")
		(13 "F.Paste" user)
		(15 "B.Paste" user)
		(5 "F.SilkS" user "F.Silkscreen")
		(7 "B.SilkS" user "B.Silkscreen")
		(1 "F.Mask" user)
		(3 "B.Mask" user)
		(17 "Dwgs.User" user "User.Drawings")
		(19 "Cmts.User" user "User.Comments")
		(21 "Eco1.User" user "User.Eco1")
		(23 "Eco2.User" user "User.Eco2")
		(25 "Edge.Cuts" user)
		(27 "Margin" user)
		(31 "F.CrtYd" user "F.Courtyard")
		(29 "B.CrtYd" user "B.Courtyard")
		(35 "F.Fab" user)
		(33 "B.Fab" user)
	)
	(setup
		(pad_to_mask_clearance 0)
		(allow_soldermask_bridges_in_footprints no)
	)
	(net 0 "")
	(embedded_fonts no)
)
"""


def default_name(project_dir):
    """Stem for new design files: an existing design's, else the folder's."""
    try:
        names = sorted(os.listdir(project_dir))
    except OSError:
        names = []
    for ext in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        for n in names:
            if n.endswith(ext):
                return n[:-len(ext)]
    base = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(os.path.normpath(project_dir)))
    return base[:64] or "project"


def _write_new(path, text):
    """Create `path` with `text`; False when it already exists."""
    try:
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(text)
    except FileExistsError:
        return False
    return True


def create(project_dir, kinds=KINDS, name=None):
    """Write the missing design files; returns the names it created."""
    name = name or default_name(project_dir)
    if not NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError("bad project name: %s" % name)
    for kind in kinds:
        if kind not in KINDS:
            raise ValueError("kind must be sch or pcb")
    made = []
    pro = name + ".kicad_pro"
    # a second .kicad_pro would win the readers that take the first one
    # (rules, topology, default_name): a further design shares the project's
    has_pro = any(n.endswith(".kicad_pro") for n in os.listdir(project_dir))
    if not has_pro and _write_new(os.path.join(project_dir, pro),
                  json.dumps({"meta": {"filename": pro, "version": 3}}, indent=2) + "\n"):
        made.append(pro)
    for kind, text in (("sch", SCH % uuid.uuid4()), ("pcb", PCB)):
        if kind in kinds and _write_new(os.path.join(project_dir, "%s.kicad_%s" % (name, kind)), text):
            made.append("%s.kicad_%s" % (name, kind))
    return made


# ---- library tables ------------------------------------------------------- #
# kicad-cli resolves a symbol's or footprint's library through the project
# table (and the user's global one, which a fresh KiCad install does not have
# yet). A part from a library that neither names is an ERC warning on every
# instance, so a library is named in the project table when it is first used.

_NICK_RE = re.compile(r'\(lib\s+\(name\s+"?([^")\s]+)"?\)')
_MAJOR = []


def _kicad_major():
    """Major version of the installed kicad-cli ("10"); "9" when unknown."""
    if not _MAJOR:
        major = "9"
        try:
            import subprocess
            import common
            out = subprocess.run([common.kicad_cli(None), "version"], capture_output=True,
                                 text=True, timeout=20).stdout
            found = re.match(r"\s*(\d+)\.", out or "")
            if found:
                major = found.group(1)
        except (OSError, SystemExit, ValueError, subprocess.SubprocessError):
            pass
        _MAJOR.append(major)
    return _MAJOR[0]


def _ensure(project_dir, nick, path, sysdir, table_name, head, var):
    if not path:
        return False
    table = os.path.join(project_dir, table_name)
    try:
        with open(table, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        text = "(%s\n\t(version 7)\n)\n" % head
    if nick in _NICK_RE.findall(text):
        return False
    end = text.rstrip().rfind(")")
    if end < 0:
        return False                    # not a table we understand: leave it
    uri = path                          # as KiCad writes it: through its variable
    if sysdir and os.path.dirname(os.path.realpath(path)) == os.path.realpath(sysdir):
        uri = "${KICAD%s_%s_DIR}/%s" % (_kicad_major(), var, os.path.basename(path))
    line = '\t(lib (name "%s")(type "KiCad")(uri "%s")(options "")(descr ""))\n' % (nick, uri)
    tmp = table + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text[:end].rstrip("\n") + "\n" + line + ")\n")
    os.replace(tmp, table)
    return True


def ensure_library(project_dir, nick):
    """Name symbol library `nick` in the project's sym-lib-table; True when added."""
    return _ensure(project_dir, nick, library.libraries(project_dir).get(nick),
                   library.system_dir(), "sym-lib-table", "sym_lib_table", "SYMBOL")


def ensure_footprint_library(project_dir, nick):
    """Name footprint library `nick` in the project's fp-lib-table; True when added."""
    from netloomcore import footprints
    return _ensure(project_dir, nick, footprints.libraries(project_dir).get(nick),
                   footprints.system_dir(), "fp-lib-table", "fp_lib_table", "FOOTPRINT")


def ensure_for_footprint(project_dir, footprint):
    """ensure_footprint_library for a 'Library:Name' id; never raises."""
    try:
        if project_dir and ":" in str(footprint or ""):
            return ensure_footprint_library(project_dir, str(footprint).split(":", 1)[0])
    except (OSError, ValueError):
        pass
    return False
