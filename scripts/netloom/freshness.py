"""Freshness layer (v5 decision 5): source digests -> artifact staleness.

A project's sources are its KiCad schematic/board files. Derived artifacts
(fab exports, BOM, DRC/ERC reports, renders, sim outputs) record the digest of
the sources they were generated from; when those sources change, the artifacts
go stale. Artifacts depend on the source kinds they are derived from: fab/DRC
from the board, BOM/ERC/sim from the schematic, renders from both. Cheap
artifacts (renders, BOM) auto-rebuild on staleness; expensive ones (fab
export) stay one click but callers warn "board changed since last export".
The DRC gate is unchanged and does not consult this module.

State lives in <project>/.netloom/freshness.json:
    {"artifacts": {"fab": {"generated_ts": <epoch>, "source": "<sha1>"}, ...}}
where `source` is the digest of the dependency files at generation time.
"""

import glob
import hashlib
import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import time

SOURCE_SUFFIXES = (".kicad_sch", ".kicad_pcb")
KIND_OF = {".kicad_sch": "sch", ".kicad_pcb": "pcb"}
KINDS = ("sch", "pcb")

# artifact -> (dependency source kinds, glob patterns relative to the project
# dir; callers may add out-of-project files via the `extra` mapping)
ARTIFACTS = {
    "fab":     (("pcb",), ["fab/*"]),
    "drc":     (("pcb",), ["reports/*drc*"]),
    "renders": (("sch", "pcb"), ["renders/*", "reports/*render*"]),
    "bom":     (("sch",), ["reports/*bom*", "*bom*.csv"]),
    "erc":     (("sch",), ["reports/*erc*"]),
    "sim":     (("sch",), ["sim/*.raw", "sim/*.log", "sim/*.json",
                           "sim/derived/*", "*.raw"]),
}

# artifacts cheap enough to rebuild themselves when stale
AUTO_REBUILD = ("renders", "bom")


def state_path(project_dir):
    return os.path.join(project_dir, ".netloom", "freshness.json")


def source_paths(project_dir):
    """KiCad source files (schematic + board) at the project root."""
    out = []
    try:
        names = sorted(os.listdir(project_dir))
    except OSError:
        return out
    for name in names:
        if name.endswith(SOURCE_SUFFIXES):
            path = os.path.join(project_dir, name)
            if os.path.isfile(path):
                out.append(path)
    return out


def _sha1(path):
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _kind(path):
    return KIND_OF.get(os.path.splitext(path)[1])


def _dep_files(files, kinds):
    return {name: rec for name, rec in files.items()
            if _kind(name) in kinds}


def _digest(files):
    dig = hashlib.sha1()
    for name in sorted(files):
        dig.update(("%s:%s\n" % (name, files[name]["sha"])).encode("utf-8"))
    return dig.hexdigest()


def fingerprint(project_dir):
    """{digest, files:{name:{mtime, sha}}} for the project's KiCad sources."""
    files = {}
    for path in source_paths(project_dir):
        stat = os.stat(path)
        files[os.path.basename(path)] = {
            "mtime": int(stat.st_mtime),
            "sha": _sha1(path),
        }
    return {"digest": _digest(files), "files": files}


def load_state(project_dir):
    try:
        with open(state_path(project_dir), "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    if not isinstance(state.get("artifacts"), dict):
        state["artifacts"] = {}
    return state


def save_state(project_dir, state):
    import view_projects
    if view_projects.is_preview_dir(project_dir):      # a preview never writes into the BoardRepo cache
        return
    path = state_path(project_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    os.replace(tmp, path)


def artifact_paths(project_dir, name, extra=None):
    out = []
    for pattern in ARTIFACTS.get(name, ((), []))[1]:
        for path in glob.glob(os.path.join(project_dir, pattern)):
            if os.path.isfile(path):
                out.append(path)
    for path in (extra or {}).get(name, []):
        if os.path.isfile(path):
            out.append(path)
    return sorted(set(out))


def _newest_mtime(paths):
    stamps = [os.stat(path).st_mtime for path in paths if os.path.exists(path)]
    return max(stamps) if stamps else None


def stamp(project_dir, name, ts=None):
    """Record that artifact `name` was generated from its current sources."""
    if name not in ARTIFACTS:
        return
    kinds = ARTIFACTS[name][0]
    src = fingerprint(project_dir)
    state = load_state(project_dir)
    state["artifacts"][name] = {
        "generated_ts": float(time.time() if ts is None else ts),
        "source": _digest(_dep_files(src["files"], kinds)),
    }
    save_state(project_dir, state)


def status(project_dir, extra=None):
    """Freshness report: {source, artifacts:[{name, generated_ts, stale}]}.

    Artifacts with files on disk but no recorded generation get back-filled:
    they count as fresh only when they postdate the newest change of the
    sources they derive from.
    """
    src = fingerprint(project_dir)
    state = load_state(project_dir)
    artifacts = []
    dirty = False
    for name in sorted(ARTIFACTS):
        kinds = ARTIFACTS[name][0]
        dep = _digest(_dep_files(src["files"], kinds))
        record = state["artifacts"].get(name)
        if not isinstance(record, dict):
            paths = artifact_paths(project_dir, name, extra)
            generated = _newest_mtime(paths)
            if generated is None:
                continue  # never generated -> not an artifact yet
            newest_src = max([rec["mtime"] for rec in
                              _dep_files(src["files"], kinds).values()] or [0])
            record = {
                "generated_ts": float(generated),
                "source": dep if generated >= newest_src else "",
            }
            state["artifacts"][name] = record
            dirty = True
        artifacts.append({
            "name": name,
            "generated_ts": record.get("generated_ts"),
            "stale": record.get("source") != dep,
            "auto": name in AUTO_REBUILD,
        })
    if dirty:
        save_state(project_dir, state)
    return {"source": src, "artifacts": artifacts}


def stale_names(project_dir, extra=None):
    return [a["name"] for a in status(project_dir, extra)["artifacts"]
            if a["stale"]]


def auto_stale_names(project_dir, extra=None):
    """Stale artifacts that should rebuild themselves right now."""
    return [a["name"] for a in status(project_dir, extra)["artifacts"]
            if a["stale"] and a["auto"]]
