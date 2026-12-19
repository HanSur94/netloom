"""S-expression parse/serialize for KiCad files (shared by sch_model/pcb_model).

kiutils remains the verify authority (kicad_file_summary.py) but its parser
chokes on some KiCad 10 boards, so the edit models parse the files themselves
here. Atoms keep their exact source text (bare symbol/number or quoted string),
so parse -> dumps is content-stable: an untouched file round-trips byte-for-byte
(asserted in tests/test_pcb_model.py and tests/test_sch_model.py).

Two writer styles are reproduced exactly:
  * dumps()     - pcbnew (KiCad 9 / 10): a port of KiCad's own Prettify -
                  child lists on their own line, (xy ...) runs compacted,
                  long atom lists wrapped at column 72.
  * dumps_sch() - eeschema (KiCad 9): the root opener sits at one tab with its
                  children, (pts ...) keeps its (xy ...) children on a single
                  line, and a trailing (embedded_fonts ...) inside a lib_symbols
                  symbol is written three levels deep while that symbol's
                  closing paren lands one level deep (eeschema's own quirk).
"""

from __future__ import annotations


class Atom:
    """A leaf token kept verbatim from the source."""

    __slots__ = ("text", "quoted")

    def __init__(self, text, quoted=False):
        self.text = text
        self.quoted = quoted

    def __str__(self):
        return self.text

    def __repr__(self):
        return "Atom(%r, quoted=%r)" % (self.text, self.quoted)

    def __eq__(self, other):
        if isinstance(other, Atom):
            return self.text == other.text and self.quoted == other.quoted
        if isinstance(other, str):
            return self.text == other
        return NotImplemented

    def __hash__(self):
        return hash(self.text)


class Node(list):
    """An s-expression list; element 0 is the head Atom when well-formed."""

    @property
    def head(self):
        return self[0].text if self and isinstance(self[0], Atom) else None


def atom(value, quoted=False):
    return Atom(str(value), quoted)


def parse(text):
    """Parse one top-level s-expression from text into a Node."""
    pos = 0
    n = len(text)
    stack = []
    root = None
    while pos < n:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch == "(":
            node = Node()
            if stack:
                stack[-1].append(node)
            elif root is None:
                root = node
            else:
                raise ValueError("multiple top-level expressions")
            stack.append(node)
            pos += 1
            continue
        if ch == ")":
            if not stack:
                raise ValueError("unbalanced ')' at offset %d" % pos)
            stack.pop()
            pos += 1
            continue
        if not stack:
            raise ValueError("atom outside any list at offset %d" % pos)
        if ch == '"':
            end = pos + 1
            while end < n:
                if text[end] == "\\":
                    end += 2
                    continue
                if text[end] == '"':
                    break
                end += 1
            if end >= n:
                raise ValueError("unterminated string at offset %d" % pos)
            stack[-1].append(Atom(text[pos + 1:end], quoted=True))
            pos = end + 1
        else:
            end = pos
            while end < n and not text[end].isspace() and text[end] not in "()":
                end += 1
            stack[-1].append(Atom(text[pos:end]))
            pos = end
    if stack:
        raise ValueError("unclosed '(' at end of input")
    if root is None:
        raise ValueError("empty expression")
    return root


def fmt_num(value):
    """Format a coordinate the way KiCad's writers do: plain decimal, no
    trailing zeros ("124" not "124.0", "124.5" kept as is)."""
    v = float(value)
    if v == 0.0:
        return "0"
    s = "%.10f" % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-") else s


def _token(item):
    return '"%s"' % item.text if item.quoted else item.text


def _inline(node):
    return "(" + " ".join(_token(t) for t in node) + ")"


def _split(node):
    """(scalar atoms before the first child, child lists, trailing atoms)."""
    toks, kids, tail = [], [], []
    for item in node:
        if isinstance(item, Node):
            kids.append(item)
        elif kids:
            tail.append(item)
        else:
            toks.append(item)
    return toks, kids, tail


# pcbnew's KICAD_FORMAT::Prettify (KiCad 9 / 10), token for token: every list
# opens on its own line at its depth, except an (xy ...) right after another
# (xy ...) while the line is shorter than 99 columns; a space between atoms
# past column 72 becomes a newline at the list's depth, and a list closes on
# its own line when it holds lists or wrapped. Columns count a tab as one.
_XY_COLUMN_LIMIT = 99
_WRAP_COLUMN = 72


def dumps(node):
    """Serialize a Node back to pcbnew/KiCad-10 style s-expression text."""
    out = []
    st = {"col": 0, "xy": False, "multi": False}

    def emit(node, depth):
        is_xy = node.head == "xy"
        if not out:
            out.append("(")
            st["col"] = 1
        elif st["xy"] and is_xy and st["col"] < _XY_COLUMN_LIMIT:
            out.append(" (")
            st["col"] += 2
        else:
            out.append("\n" + "\t" * depth + "(")
            st["col"] = depth + 1
        st["xy"] = is_xy
        inner = depth + 1
        last_was_list = False
        for i, item in enumerate(node):
            if isinstance(item, Node):
                emit(item, inner)
                last_was_list = True
                continue
            if i:
                if st["xy"] or st["col"] < _WRAP_COLUMN:
                    out.append(" ")
                    st["col"] += 1
                else:
                    out.append("\n" + "\t" * inner)
                    st["col"] = inner
                    st["multi"] = True
            tok = _token(item)
            out.append(tok)
            st["col"] += len(tok)
            last_was_list = False
        if last_was_list or st["multi"]:
            out.append("\n" + "\t" * depth + ")")
            st["col"] = depth + 1
            st["multi"] = False
        else:
            out.append(")")
            st["col"] += 1

    emit(node, 0)
    return "".join(out)


def dumps_sch(root):
    """Serialize a Node back to eeschema/KiCad-9 style schematic text."""
    toks, kids, tail = _split(root)
    out = ["\t(" + " ".join(_token(t) for t in toks)]
    out.extend(_dumps_sch_node(kid, 1) for kid in kids)
    if tail:
        out.append("\t" + " ".join(_token(t) for t in tail))
    out.append(")")
    return "\n".join(out)


def _dumps_sch_node(node, indent):
    pad = "\t" * indent
    toks, kids, tail = _split(node)
    if not kids and not tail:
        return pad + "(" + " ".join(_token(t) for t in toks) + ")"
    # eeschema quirk: the (embedded_fonts ...) trailing a lib_symbols symbol
    # is emitted two levels deeper and the symbol closes one level deeper.
    quirk = (node.head == "symbol" and not tail and kids
             and kids[-1].head == "embedded_fonts"
             and any(kid.head == "symbol" for kid in kids))
    out = [pad + "(" + " ".join(_token(t) for t in toks)]
    if node.head == "pts" and kids and all(kid.head == "xy" for kid in kids):
        out.append("\t" * (indent + 1) + " ".join(_inline(kid) for kid in kids))
    else:
        for i, kid in enumerate(kids):
            deep = quirk and i == len(kids) - 1
            out.append(_dumps_sch_node(kid, indent + (3 if deep else 1)))
    if tail:
        out.append("\t" * (indent + 1) + " ".join(_token(t) for t in tail))
    out.append("\t" * (indent + (1 if quirk else 0)) + ")")
    return "\n".join(out)


def children(node, name):
    """Direct child Nodes whose head is name."""
    return [i for i in node if isinstance(i, Node) and i.head == name]


def child(node, name):
    """First direct child Node whose head is name, else None."""
    for i in node:
        if isinstance(i, Node) and i.head == name:
            return i
    return None


def values(node, name):
    """Scalar atom texts of the first child with the given head."""
    c = child(node, name)
    return [a.text for a in c[1:] if isinstance(a, Atom)] if c else []


def value(node, name, default=None):
    vals = values(node, name)
    return vals[0] if vals else default


def remove_child(node, name):
    """Drop every direct child with the given head; returns count removed."""
    kept = [i for i in node
            if not (isinstance(i, Node) and i.head == name)]
    removed = len(node) - len(kept)
    node[:] = kept
    return removed


def unescape(text):
    """Display text of a quoted atom (KiCad escapes \\" \\\\ and \\n)."""
    if "\\" not in text:
        return text
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append("\n" if nxt == "n" else nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)
