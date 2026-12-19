"""Part data (pins + package): schema check, design checks, generator input.

One format carries a part from a datasheet to the generator (`part_gen`):
`part_schema.json` next to this file. `validate` reports errors (the data
cannot become a part) and warnings (it can, but look again); it never raises
and never exits. `normalize` repairs what is safe to repair. `facts`
turns checked data into what `part_gen.gen_symbol` / `gen_footprint` take.
"""

import json
import os
import re

import part_packages

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "part_schema.json")
SUPPLY_RE = re.compile(r"^(V(CC|DD|SS|EE|BAT|IN|BUS|REF)?[A-Z0-9_+-]{0,4}|A?GND[A-Z0-9_]{0,3}|"
                       r"[AD]?V(CC|DD|SS)[A-Z0-9_]{0,3}|PGND|DGND|GNDA|GNDD|EP|[+-]?\d+V\d*)$")
SUPPLY_NAMES = ("VCC", "VDD", "VSS", "VEE", "GND", "AGND", "DGND", "PGND", "VBAT", "AVDD",
                "AVCC", "DVDD", "VDDA", "VSSA", "VDDIO")
POWER = ("power_in", "power_out")
_SCHEMA = {}


def schema():
    if not _SCHEMA:
        with open(SCHEMA_PATH, encoding="utf-8") as fh:
            _SCHEMA.update(json.load(fh))
    return _SCHEMA


def _is(value, kind):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return True


def _check(value, rule, where, out):
    """The subset of JSON schema that part_schema.json uses."""
    kind = rule.get("type")
    if kind and not _is(value, kind):
        out.append("%s must be %s %s" % (where, "an" if kind[0] in "aeio" else "a", kind))
        return
    if "enum" in rule and value not in rule["enum"]:
        out.append("%s must be one of: %s" % (where, ", ".join(map(str, rule["enum"]))))
        return
    if isinstance(value, str):
        if len(value.strip()) < rule.get("minLength", 0):
            out.append("%s must not be empty" % where)
        if len(value) > rule.get("maxLength", 1 << 30):
            out.append("%s is longer than %d characters" % (where, rule["maxLength"]))
    if _is(value, "number"):
        if "minimum" in rule and value < rule["minimum"]:
            out.append("%s must be at least %s" % (where, rule["minimum"]))
        if "exclusiveMinimum" in rule and value <= rule["exclusiveMinimum"]:
            out.append("%s must be greater than %s" % (where, rule["exclusiveMinimum"]))
    if isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            out.append("%s needs at least %d item(s)" % (where, rule["minItems"]))
        if len(value) > rule.get("maxItems", 1 << 30):
            out.append("%s has more than %d items" % (where, rule["maxItems"]))
        for i, item in enumerate(value):
            _check(item, rule.get("items") or {}, "%s[%d]" % (where, i), out)
    if isinstance(value, dict):
        for key in rule.get("required", ()):
            if key not in value:
                out.append("%s.%s is missing" % (where, key) if where else "%s is missing" % key)
        for key, sub in (rule.get("properties") or {}).items():
            if key in value:
                _check(value[key], sub, "%s.%s" % (where, key) if where else key, out)


def is_supply(name):
    text = str(name or "").strip().upper().lstrip("~/").replace(" ", "")
    return text in SUPPLY_NAMES or bool(re.fullmatch(r"(V(CC|DD|SS|EE)|[AD]?GND)\d?", text))


def normalize(data):
    """A copy with supply pins typed power_in and names trimmed (safe repairs)."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    pins = []
    for pin in data.get("pins") if isinstance(data.get("pins"), list) else []:
        if isinstance(pin, dict):
            pin = dict(pin)
            if isinstance(pin.get("name"), str):
                pin["name"] = pin["name"].strip()
            if isinstance(pin.get("number"), str) and pin["number"].strip().isdigit():
                pin["number"] = int(pin["number"].strip())
            if is_supply(pin.get("name")) and pin.get("type") not in POWER:
                pin["type"] = "power_in"
                pin.pop("guess", None)          # the name settles it
            if pin.get("guess") is False:
                del pin["guess"]                # only a guess is worth carrying
            if "page" in pin:
                pin["page"] = _page(pin["page"])
        pins.append(pin)
    out["pins"] = pins
    if isinstance(data.get("dims"), dict) and isinstance(data["dims"].get("sources"), dict):
        out["dims"] = dict(data["dims"])
        out["dims"]["sources"] = {k: _origin(v) for k, v in data["dims"]["sources"].items()}
    spice = data.get("spice")
    if isinstance(spice, dict) and isinstance(spice.get("vf_points"), list):
        out["spice"] = dict(spice, vf_points=[
            dict(pt, page=_page(pt["page"])) if isinstance(pt, dict) and "page" in pt else pt
            for pt in spice["vf_points"]])
    return out


def _page(value):
    """A page given as digits becomes a number; anything else stays for validate."""
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return value


def _origin(value):
    """Origin of one dimension: {"page": n} or {"standard_table": True} (no page)."""
    if isinstance(value, str) and value.strip().lower().replace("_", " ") == "standard table":
        return {"standard_table": True}
    if not isinstance(value, dict):
        return {"page": _page(value)}
    value = dict(value)
    if "page" in value:
        value["page"] = _page(value["page"])
    if value.get("standard_table") is True:
        value.pop("page", None)
    return value


DIM_KEYS = ("pad_count", "pad_size_mm", "body_size_mm", "smd")


def package_dims(data):
    """(dims for the generator, source, problem). source: "table" | "data" | None."""
    table = part_packages.resolve(data.get("package"))
    dims = data.get("dims")
    if table and not (isinstance(dims, dict) and dims.get("override") is True):
        return table, "table", None
    if not isinstance(dims, dict):
        return None, None, ("package %r is not in the package table and no dimensions "
                            "are given" % (data.get("package") or ""))
    missing = [k for k in DIM_KEYS if k not in dims]
    count = dims.get("pad_count")
    if isinstance(count, int) and count > 1 and "pitch_mm" not in dims:
        missing.append("pitch_mm")
    layout = dims.get("layout") or "single"
    if layout != "single" and "row_span_mm" not in dims:
        missing.append("row_span_mm")
    if missing:
        return None, None, "dims is missing: %s" % ", ".join(missing)
    if layout == "dual" and count % 2:
        return None, None, "a dual layout needs an even pad_count, not %d" % count
    if layout == "quad" and count % 4:
        return None, None, "a quad layout needs a pad_count divisible by 4, not %d" % count
    if layout == "sot":
        sides = dims.get("sides")
        if not sides:
            return None, None, "a sot layout needs sides [left, right]"
        total = sides[0] + sides[1] + (1 if "tab_pad_mm" in dims else 0)
        if not 1 <= sides[0] <= 3 or sides[1] > 3 or total != count:
            return None, None, ("a sot layout needs pad_count = sides + tab, "
                                "not %d for sides %s%s" % (
                                    count, sides, " and a tab" if "tab_pad_mm" in dims else ""))
    out = {"body_w": float(dims["body_size_mm"][0]), "body_h": float(dims["body_size_mm"][1]),
           "pad_w": float(dims["pad_size_mm"][0]), "pad_h": float(dims["pad_size_mm"][1]),
           "pitch": float(dims["pitch_mm"]) if "pitch_mm" in dims else None,
           "pad_count": count, "smd": dims["smd"]}
    if layout != "single":
        if layout == "sot":
            out.update(sides=list(dims["sides"]),
                       tab=[float(v) for v in dims["tab_pad_mm"]] if "tab_pad_mm" in dims else None)
        out.update(layout=layout, span=float(dims["row_span_mm"]),
                   ep=[float(v) for v in dims["exposed_pad_mm"]]
                   if "exposed_pad_mm" in dims else None)
    return out, "data", None


def pad_total(dims):
    return dims["pad_count"] + (1 if dims.get("ep") else 0)


def validate(data):
    """{"errors": [...], "warnings": [...]}; never raises."""
    errors, warnings = [], []
    try:
        _check(data, schema(), "", errors)
        if errors:
            return {"errors": errors, "warnings": warnings}
        seen, dup = set(), []
        for pin in data["pins"]:
            if pin["number"] in seen and pin["number"] not in dup:
                dup.append(pin["number"])
            seen.add(pin["number"])
        if dup:
            errors.append("duplicate pin number(s): %s" % ", ".join(map(str, sorted(dup))))
        for key, src in ((data.get("dims") or {}).get("sources") or {}).items():
            if "page" in src and src.get("standard_table"):
                errors.append("dims.sources.%s is a page or standard_table, not both" % key)
        dims, _source, problem = package_dims(data)
        if problem:
            errors.append(problem)
        elif len(data["pins"]) not in (dims["pad_count"], pad_total(dims)):
            warnings.append("the part has %d pin(s) but the package has %d pad(s)"
                            % (len(data["pins"]), dims["pad_count"]))
        for pin in data["pins"]:
            if is_supply(pin["name"]) and pin["type"] not in POWER:
                warnings.append("pin %d (%s) looks like a supply pin but is typed %s"
                                % (pin["number"], pin["name"], pin["type"]))
    except Exception as exc:                 # a checker never takes the caller down
        errors.append("part data could not be checked: %s" % str(exc)[:160])
    return {"errors": errors, "warnings": warnings}


def facts(data):
    """Generator facts of checked data (call `validate` first)."""
    dims, _source, problem = package_dims(data)
    if problem:
        raise ValueError(problem)
    package = part_packages.canonical(data.get("package")) or str(data.get("package") or "")
    return {"mpn": data["part"], "lcsc": "", "manufacturer": data.get("manufacturer") or "",
            "desc": data.get("description") or "", "datasheet": data.get("datasheet") or "",
            "package": package,
            "pins": sorted(({"number": p["number"], "name": p["name"], "type": p["type"]}
                            for p in data["pins"]), key=lambda p: p["number"]),
            "dims": dims}
