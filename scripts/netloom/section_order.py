"""Signal-flow order of a schematic's sections (pure; no KiCad, no agent_board).

    order_sections(sections, links, values) -> [section name, ...]

`sections` is a list of {"name", "refs", "x"} (x = the section's position on
the sheet), `links` has the shape agent_board._links returns,
{(ref_a, ref_b): weight}, and `values` maps a ref to its value text.

The first section is the one with the most J/P refs (connectors). The others
follow by breadth-first hop count from it over the section graph (strong edges
first, see below). Within one hop count the guessed role decides (connector, protection, regulator, MCU,
outputs, no role), then the smaller sheet x, then the name. Sections that the
start cannot reach come last, by the same tie-breaks.

The distance uses the strongest single ref-to-ref weight between two sections
(`section_graph(..., combine=max)`; the default sums them), so a rail shared
by many parts weighs little per pair, however many parts a section holds.
Edges with a weight of at most `min_weight` (default 0.4: a 2- or 3-part net
counts, a rail of 4+ parts does not) are weak: they only reach sections that
no strong path reaches, and those come after all strongly reached ones.
"""
import itertools
import re

CONNECTOR, PROTECTION, REGULATOR, MCU, OUTPUT, NO_ROLE = range(6)

OUTPUT_PREFIXES = ("LED", "Q", "K", "M", "BZ", "LS")
REGULATOR_WORDS = ("ldo", "buck", "boost", "regul", "dc-dc", "dcdc", "converter",
                   "ams1117", "lm317", "lm1117", "lm257", "lm259", "lm262", "lm266", "lm267", "lm273", "lm274",
                   "lm293", "lm294",
                   "lm78", "lm79", "tps5", "tps6", "tps7", "mp1584", "mp2307",
                   "xl40", "xl70", "ap2112", "ap1117", "mic29", "mic55", "l78",
                   "l79", "ld1117", "ld39", "ncp1117", "ncp11")
MCU_WORDS = ("mcu", "esp", "stm", "atmega")


def prefix(ref):
    """Leading letters of a reference, upper case: 'tvs3' -> 'TVS'."""
    m = re.match(r"[A-Za-z]+", ref or "")
    return m.group(0).upper() if m else ""


def ref_role(ref, value=""):
    """Role index of one part, NO_ROLE if it matches none."""
    p, v = prefix(ref), (value or "").lower()
    if p in ("J", "P"):
        return CONNECTOR
    if p == "D" and "led" in v:
        return OUTPUT
    if p in ("D", "F", "TVS"):
        return PROTECTION
    if p == "U" and (any(w in v for w in REGULATOR_WORDS) or re.search(r"\breg\b", v)):
        return REGULATOR
    if p == "U" and any(w in v for w in MCU_WORDS):
        return MCU
    if p in OUTPUT_PREFIXES:
        return OUTPUT
    return NO_ROLE


def section_role(refs, values):
    """The earliest role any member part matches."""
    return min((ref_role(r, values.get(r, "")) for r in refs), default=NO_ROLE)


def _rail_sums(max_nets=3, max_parts=64):
    """Pair weights that sums of 1/(k-1) over rail-sized nets (k >= 4) can make."""
    terms = [1.0 / (k - 1) for k in range(4, max_parts + 1)]
    sums = set()
    for n in range(1, max_nets + 1):
        for combo in itertools.combinations_with_replacement(terms, n):
            sums.add(round(sum(combo), 9))
    return sums


_RAIL_SUMS = _rail_sums()


def rail_only(w):
    """True if a pair weight can be explained by shared rails alone.

    agent_board._links adds 1/(k-1) per shared net, so GND (0.2) and a supply
    rail (0.25) on the same two parts sum to 0.45, which looks like a 3-part
    signal net. Such a sum is made of terms <= 1/3 only; a signal net of 2 or 3
    parts adds 1 or 0.5. A weight of 0.5 or more is always read as a signal (0.5 is also 1/3 + 1/6).
    """
    return w < 0.5 - 1e-9 and round(w, 9) in _RAIL_SUMS


def section_graph(sections, links, combine=sum):
    """{name: {other name: weight}}: ref weights between different sections.

    `combine` folds the ref-pair weights of one section pair: `sum` (default)
    or `max` (strongest single pair; does not grow with section size).

    Each unordered ref pair counts once even if `links` holds both directions.
    """
    owner = {}
    for s in sections:
        for r in s["refs"]:
            owner.setdefault(r, s["name"])
    pairs = {}
    seen = set()
    for (a, b), w in links.items():
        sa, sb = owner.get(a), owner.get(b)
        if sa is None or sb is None or sa == sb or (b, a) in seen:
            continue
        seen.add((a, b))
        pairs.setdefault((sa, sb), []).append(w)
        pairs.setdefault((sb, sa), []).append(w)
    graph = {s["name"]: {} for s in sections}
    for (sa, sb), ws in pairs.items():
        graph[sa][sb] = combine(ws)
    return graph


def order_sections(sections, links, values, section_order=None, min_weight=0.4):
    """Section names in signal-flow order; see the module doc.

    `section_order` names sections to pin to the front, in that order; an
    unknown name raises ValueError listing the existing names.
    """
    names = [s["name"] for s in sections]
    pinned = list(dict.fromkeys(section_order or []))
    unknown = [n for n in pinned if n not in names]
    if unknown:
        raise ValueError("unknown section %s; sections are: %s"
                         % (", ".join(repr(n) for n in unknown), ", ".join(names)))
    if not sections:
        return []

    by_name = {s["name"]: s for s in sections}
    # strongest single ref pair, not the sum: a rail touching m parts in each of
    # two sections would otherwise weigh m*m/(k-1) and outrank the signal chain
    graph = section_graph(sections, links, combine=max)
    role = {n: section_role(by_name[n]["refs"], values) for n in names}

    def tie(n):
        return (role[n], by_name[n].get("x", 0.0), n)

    def connectors(n):
        return sum(1 for r in by_name[n]["refs"] if prefix(r) in ("J", "P"))

    start = min(names, key=lambda n: (-connectors(n),) + tie(n))
    # Breadth-first hops from the start over the strong edges only (strongest
    # pair weight > min_weight): a rail shared by many parts has a low pair
    # weight, so it does not pull every section to hop 1. Sections that only
    # weak edges reach come after all strongly reached ones, by hops over all
    # edges from the strongly reached set. Role, x, name break ties in a hop.
    def bfs(g, seeds, floor):
        dist, frontier = dict(seeds), list(seeds)
        while frontier:
            nxt = []
            for n in frontier:
                for m, w in g[n].items():
                    if m not in dist and w > floor:
                        dist[m] = dist[n] + 1
                        nxt.append(m)
            frontier = nxt
        return dist

    # a pair weight that shared rails alone can sum to is no signal tie
    signal = {p: w for p, w in links.items() if not rail_only(w)}
    strong = bfs(section_graph(sections, signal, combine=max), {start: 0}, min_weight)
    weak = bfs(graph, {n: 0 for n in strong}, 0.0)
    far = float("inf")

    def key(n):
        if n in strong:
            return (0, strong[n]) + tie(n)
        return (1, weak.get(n, far)) + tie(n)
    computed = sorted(names, key=key)
    return pinned + [n for n in computed if n not in pinned]
