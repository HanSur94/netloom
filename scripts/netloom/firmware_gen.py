#!/usr/bin/env python3
"""Firmware scaffolding from the schematic: pin map, pins.h, platformio.ini.

pin_map(netlist, ref, chip) lists the GPIO pins of one microcontroller that
sit on a signal net, in netlist order. generate(sch_path, ref, chip) writes
<project>/firmware/pins.h and <project>/firmware/platformio.ini from it.

write_source() writes one firmware source file, strictly inside firmware/.
build() runs `pio run -d firmware` and returns the ELF or the compiler errors.

All return plain dicts: {"ok": True, ...} or
{"ok": False, "error": <code>, "message": <text>}.
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import board_sync  # noqa: E402
import common  # noqa: E402

# chip name (as in the labwired chip list) -> PlatformIO board id
CHIP_BOARDS = {
    "stm32f103": "bluepill_f103c8",
    "atmega328p": "uno",
    "atmega2560": "megaatmega2560",
}

_PORT = re.compile(r"P[A-Z]\d+")
_PLATFORM = {"stm32f103": "ststm32", "atmega328p": "atmelavr", "atmega2560": "atmelavr"}


def _refuse(error, message):
    return {"ok": False, "error": error, "message": message}


def _define_base(net):
    return re.sub(r"[^A-Z0-9_]", "_", net.upper()) + "_PIN"


def _is_signal(net, pintype):
    """Power and no-connect pins are not firmware pins."""
    if not net or net.startswith("unconnected-"):
        return False
    return not (pintype.startswith("power_") or "no_connect" in pintype)


def pin_map(netlist, ref, chip):
    if chip not in CHIP_BOARDS:
        return _refuse("unknown_chip", "unknown chip %r: use one of %s"
                       % (chip, ", ".join(CHIP_BOARDS)))
    refs = sorted({n[0] for net in netlist["nets"] for n in net["nodes"]}
                  | {c["ref"] for c in netlist["components"]})
    if ref not in refs:
        return _refuse("unknown_ref", "ref %r is not in the netlist: refs are %s"
                       % (ref, ", ".join(refs) or "(none)"))
    pins, used, per_net = [], set(), {}
    for net in netlist["nets"]:
        name = net["name"]
        for nref, pad, function, pintype in net["nodes"]:
            if nref != ref or not _is_signal(name, pintype):
                continue
            port = _PORT.match(function.split("/")[0])
            if not port:
                continue
            base = _define_base(name)
            count = per_net.get(name, 0) + 1
            define = base if count == 1 else "%s_%d" % (base, count)
            while define in used:               # another net sanitised to the same name
                count += 1
                define = "%s_%d" % (base, count)
            per_net[name] = count
            used.add(define)
            pins.append({"port": port.group(0), "net": name, "define": define, "pad": pad})
    return {"ok": True, "ref": ref, "chip": chip, "board": CHIP_BOARDS[chip], "pins": pins}


def _load_netlist(sch_path):
    """kicad-cli's export when available, else the <stem>.net beside the schematic."""
    try:
        return board_sync.read_netlist(sch_path)
    except board_sync.SyncError:
        pass
    net_path = os.path.splitext(sch_path)[0] + ".net"
    if not os.path.isfile(net_path):
        raise board_sync.SyncError("no netlist: kicad-cli is not available and %s does not exist"
                                   % os.path.basename(net_path))
    with open(net_path, encoding="utf-8") as fh:
        return board_sync.parse_netlist(fh.read())


def _pins_h(pins):
    lines = ["// Generated from the schematic by Netloom. Do not edit.",
             "#pragma once", ""]
    lines += ["#define %s %s  // net %s" % (p["define"], p["port"], p["net"]) for p in pins]
    return "\n".join(lines) + "\n"


def _platformio_ini(chip):
    return ("[env:%s]\nplatform = %s\nboard = %s\nframework = arduino\n"
            % (chip, _PLATFORM[chip], CHIP_BOARDS[chip]))


def generate(sch_path, ref, chip):
    if chip not in CHIP_BOARDS:                 # refuse before touching the netlist
        return pin_map({"components": [], "nets": []}, ref, chip)
    try:
        netlist = _load_netlist(sch_path)
    except (board_sync.SyncError, OSError, ValueError) as exc:
        return _refuse("netlist", str(exc))
    res = pin_map(netlist, ref, chip)
    if not res["ok"]:
        return res
    out = os.path.join(os.path.dirname(os.path.abspath(sch_path)), "firmware")
    os.makedirs(out, exist_ok=True)
    files = {"pins.h": _pins_h(res["pins"]), "platformio.ini": _platformio_ini(chip)}
    for name, text in files.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    res["files"] = [os.path.join(out, n) for n in files]
    return res


# ---- source files -------------------------------------------------------------

SOURCE_EXTENSIONS = (".c", ".cpp", ".h", ".ini")
MAX_SOURCE_BYTES = 256 * 1024
BUILD_TIMEOUT = 900             # seconds
MAX_ERRORS = 20


def _inside(root, path):
    return os.path.commonpath([root, path]) == root


def write_source(project_dir, rel_path, text):
    """Write text to <project_dir>/<rel_path>, which must be a .c/.cpp/.h/.ini
    file inside firmware/. Nothing is written when the path is refused."""
    if not isinstance(rel_path, str) or not rel_path or "\0" in rel_path:
        return _refuse("bad_path", "path must be a non-empty string")
    if not isinstance(text, str):
        return _refuse("bad_text", "file content must be text")
    norm = rel_path.replace("\\", "/")
    parts = norm.split("/")
    if norm.startswith("/") or re.match(r"[A-Za-z]:", norm):
        return _refuse("bad_path", "path must be relative to the project: %s" % rel_path)
    if ".." in parts:
        return _refuse("bad_path", "path must not contain '..': %s" % rel_path)
    if len(parts) < 2 or parts[0] != "firmware" or "" in parts[1:]:
        return _refuse("bad_path", "only files inside firmware/ can be written: %s" % rel_path)
    if os.path.splitext(parts[-1])[1].lower() not in SOURCE_EXTENSIONS:
        return _refuse("bad_extension", "only %s files can be written: %s"
                       % (", ".join(SOURCE_EXTENSIONS), rel_path))
    if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
        return _refuse("too_large", "file is larger than %d KiB" % (MAX_SOURCE_BYTES // 1024))

    root = os.path.realpath(project_dir)
    fw_root = os.path.join(root, "firmware")
    target = os.path.join(root, *parts)
    # realpath follows symlinks in the part that exists (parents and the target itself)
    if (os.path.realpath(fw_root) != fw_root
            or not _inside(fw_root, os.path.realpath(target))):
        return _refuse("bad_path", "path leaves firmware/ through a symlink: %s" % rel_path)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        return _refuse("write_failed", "cannot write %s: %s" % (rel_path, exc))
    return {"ok": True, "path": target}


# ---- build --------------------------------------------------------------------

_COMPILER_ERROR = re.compile(r"^(\S[^:\n]*):(\d+)(?::\d+)?:\s*(?:fatal )?error:\s*(.*?)\s*$")


def _compiler_errors(output):
    found = []
    for line in output.splitlines():
        m = _COMPILER_ERROR.match(line)
        if m:
            found.append("%s:%s: %s" % m.groups())
    return found[:MAX_ERRORS]


def _newest_elf(root):
    base = os.path.join(root, "firmware", ".pio", "build")
    elfs = []
    if os.path.isdir(base):
        for env in os.listdir(base):
            elf = os.path.join(base, env, "firmware.elf")
            if os.path.isfile(elf):
                elfs.append(elf)
    return max(elfs, key=os.path.getmtime) if elfs else None


def build(project_dir, explicit=None, timeout=None):
    """Run `pio run -d firmware` in the project. On success {"ok": True, "elf":
    <absolute path>}; otherwise {"ok": False, "error": <code>, "message", and
    "errors": ["file:line: message", ...] for a failed build}. Never raises."""
    found = common.platformio(explicit)
    if not found["available"]:
        return _refuse("tool_missing", found["hint"])
    limit = BUILD_TIMEOUT if timeout is None else timeout
    root = os.path.realpath(project_dir)
    if not os.path.isfile(os.path.join(root, "firmware", "platformio.ini")):
        return _refuse("no_firmware",
                       "firmware/platformio.ini does not exist: generate the firmware first")
    try:
        proc = subprocess.run([found["path"], "run", "-d", "firmware"], cwd=root,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        return _refuse("timeout", "PlatformIO build timed out after %ss" % limit)
    except OSError as exc:
        return _refuse("tool_missing",
                       "cannot run PlatformIO: %s (pip install platformio)" % exc)
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        res = _refuse("build_failed", "PlatformIO build failed (rc=%d): %s"
                      % (proc.returncode, common.tail(output, 300)))
        res["errors"] = _compiler_errors(output)
        return res
    elf = _newest_elf(root)
    if not elf or not _inside(root, os.path.realpath(elf)):
        return _refuse("no_elf", "build finished but firmware/.pio/build/<env>/firmware.elf "
                                 "was not produced")
    return {"ok": True, "elf": elf}
