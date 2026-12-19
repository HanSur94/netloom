"""Schematic domain model (one .kicad_sch sheet).

Plain dataclasses filled by `load.py`. Coordinates are as written in the file:
sheet items in sheet millimetres (Y down), library items in library
millimetres (Y up). `resolve.py` turns them into world-space geometry.
Every item keeps `node`, its S-expression node, so later edit commands can
change the file losslessly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

Point = tuple  # (x, y)


@dataclass
class Effects:
    size: tuple = (1.27, 1.27)           # (height, width)
    justify_h: str = "center"            # left | center | right
    justify_v: str = "center"            # top | center | bottom
    mirror: bool = False
    hidden: bool = False
    bold: bool = False
    italic: bool = False


@dataclass
class Field:
    name: str
    text: str
    at: Point
    angle: float
    effects: Effects
    hidden: bool = False


@dataclass
class LibPin:
    number: str
    name: str
    etype: str                           # passive, input, power_in, ...
    shape: str                           # line, inverted, clock, ...
    at: Point                            # connection point (library coords)
    angle: float                         # direction from the connection point to the body
    length: float
    hidden: bool
    unit: int
    style: int
    name_size: float = 1.27
    number_size: float = 1.27


@dataclass
class LibGraphic:
    kind: str                            # rect | poly | circle | arc | bezier | text
    unit: int
    style: int
    data: dict                           # library coords
    width: float = 0.0
    fill: str = "none"                   # none | outline | background | color


@dataclass
class LibSymbol:
    lib_id: str
    extends: Optional[str] = None
    power: bool = False
    pin_name_offset: float = 0.508
    pin_names_hidden: bool = False
    pin_numbers_hidden: bool = False
    unit_count: int = 1
    graphics: list = field(default_factory=list)
    pins: list = field(default_factory=list)
    fields: list = field(default_factory=list)
    node: Any = None


@dataclass
class SymbolInstance:
    uuid: str
    lib_id: str
    lib_name: Optional[str]
    at: Point
    rot: float
    mirror: Optional[str]                # None | "x" | "y"
    unit: int
    style: int
    reference: str
    fields: list
    in_bom: bool = True
    on_board: bool = True
    dnp: bool = False
    exclude_from_sim: bool = False
    node: Any = None

    @property
    def cache_key(self):
        return self.lib_name or self.lib_id

    def field(self, name):
        for f in self.fields:
            if f.name == name:
                return f
        return None


@dataclass
class Wire:
    uuid: str
    kind: str                            # wire | bus
    pts: list
    width: float = 0.0
    node: Any = None


@dataclass
class Junction:
    uuid: str
    at: Point
    diameter: float = 0.0
    node: Any = None


@dataclass
class NoConnect:
    uuid: str
    at: Point
    node: Any = None


@dataclass
class BusEntry:
    uuid: str
    at: Point
    size: Point
    node: Any = None


@dataclass
class Label:
    uuid: str
    kind: str                            # local | global | hier
    text: str
    at: Point
    angle: float
    effects: Effects
    shape: str = ""                      # global/hier: input, output, bidirectional, ...
    fields: list = field(default_factory=list)
    node: Any = None


@dataclass
class SheetPin:
    uuid: str
    name: str
    etype: str
    at: Point
    angle: float
    effects: Effects


@dataclass
class Sheet:
    uuid: str
    at: Point
    size: Point
    name: str
    file: str
    pins: list
    fields: list
    node: Any = None


@dataclass
class Text:
    uuid: str
    text: str
    at: Point
    angle: float
    effects: Effects
    box: Optional[Point] = None          # text_box size
    node: Any = None


@dataclass
class Graphic:
    uuid: str
    kind: str                            # poly | rect | circle | arc | bezier
    data: dict
    width: float = 0.0
    fill: str = "none"
    node: Any = None


@dataclass
class Carrier:
    uuid: str
    text: str
    node: Any = None


@dataclass
class Image:
    uuid: str
    at: Point
    scale: float
    data: str
    node: Any = None


@dataclass
class Schematic:
    path: str
    version: int
    uuid: str
    paper: dict
    lib_symbols: dict                    # cache key -> LibSymbol
    symbols: list
    wires: list
    junctions: list
    no_connects: list
    bus_entries: list
    labels: list
    sheets: list
    texts: list
    graphics: list
    images: list
    tree: Any = None
    carriers: list = field(default_factory=list)   # comment carriers (see comments.py)
