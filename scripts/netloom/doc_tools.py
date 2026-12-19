"""Documents the agent can read: a thread's attachments and cached datasheets.

  doc.view-image {file}        an attached png / jpg (image content over MCP)
  doc.search {file, query}     pages of a PDF that contain the query
  doc.read {file, pages}       the text of single pages

`file` is the stored name of an attachment of the turn's thread
(.netloom/attachments/<thread>/), or a datasheet fetched with parts.datasheet
(its mpn, or the .netloom/datasheets/... path that tool returned). Nothing
else is ever opened. PDF text is extracted once per file and kept next to it
as <file>.pages.json (keyed by the file's SHA-256); no OCR. Read-only.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile

import common

DATASHEET_DIR = os.path.join(".netloom", "datasheets")
CACHE_SUFFIX = ".pages.json"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
STORED_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,199}")
THREAD_RE = re.compile(r"main|[0-9a-f]{8}")
SNIPPET = 90                 # characters of text around a hit
HITS_MAX = 20                # pages reported by one search
READ_PAGES_MAX = 6           # pages returned by one doc.read
READ_CHARS_MAX = 12000       # characters of page text returned by one doc.read
RESULT_CAP = READ_CHARS_MAX + 4000   # a doc.read result fits this as JSON
NO_TEXT = "this PDF has no extractable text (scanned pages?); no OCR is done"
TOOLS = ("doc.view-image", "doc.search", "doc.read")


class DocError(ValueError):
    pass


# ---- PDF text, extracted once ---------------------------------------------- #

def _outline(reader):
    out = []

    def walk(items, level):
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            try:
                page = reader.get_destination_page_number(item) + 1
                title = " ".join(str(item.title).split())[:120]
            except Exception:
                continue
            if title and page > 0:
                out.append({"title": title, "page": page, "level": level})
    try:
        walk(reader.outline, 0)
    except Exception:
        return []
    return out[:400]


def extract(path):
    """(page texts, outline) of a PDF. pypdf, else pdftotext; DocError names
    the missing dependency when neither is there."""
    try:
        import pypdf
    except ImportError:
        pypdf = None
    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(path)
            pages = []
            for page in reader.pages:
                try:
                    pages.append(page.extract_text() or "")
                except Exception:
                    pages.append("")
            return pages, _outline(reader)
        except Exception as exc:
            raise DocError("cannot read this PDF: %s" % str(exc)[:160])
    tool = shutil.which("pdftotext")
    if not tool:
        raise DocError("reading PDF text needs pypdf (pip install pypdf) or "
                       "pdftotext (poppler); neither is installed")
    try:
        done = subprocess.run([tool, "-layout", path, "-"], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DocError("pdftotext failed: %s" % str(exc)[:160])
    if done.returncode != 0:
        raise DocError("cannot read this PDF: %s"
                       % done.stderr.decode("utf-8", "replace").strip()[:160])
    pages = done.stdout.decode("utf-8", "replace").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return pages, []


def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def document(path):
    """{"pages": [text...], "outline": [...]} of a PDF, from the cache file
    next to it when that belongs to the file's current content."""
    sha = _sha(path)
    cache = path + CACHE_SUFFIX
    try:
        with open(cache, encoding="utf-8") as fh:
            data = json.load(fh)
        if (isinstance(data, dict) and data.get("sha256") == sha
                and isinstance(data.get("pages"), list)):
            return {"pages": data["pages"], "outline": data.get("outline") or []}
    except (OSError, ValueError):
        pass
    pages, outline = extract(path)
    data = {"sha256": sha, "pages": [str(p) for p in pages], "outline": outline}
    folder = os.path.dirname(cache)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, cache)
    except BaseException as exc:
        if os.path.exists(tmp):
            os.unlink(tmp)
        if not isinstance(exc, OSError):
            raise
    return {"pages": data["pages"], "outline": outline}


def _has_text(pages):
    return any(p.strip() for p in pages)


def search_pages(pages, query, limit=HITS_MAX):
    """[{page, count, snippet}] of the pages that contain `query` (any case)."""
    needle = " ".join(str(query).split()).lower()
    if not needle:
        raise DocError("query: the text to look for")
    hits = []
    for number, text in enumerate(pages, 1):
        flat = " ".join(text.split())
        low = flat.lower()
        at = low.find(needle)
        if at < 0:
            continue
        start = max(0, at - SNIPPET // 2)
        end = min(len(flat), at + len(needle) + SNIPPET // 2)
        hits.append({"page": number, "count": low.count(needle),
                     "snippet": ("…" if start else "") + flat[start:end]
                                + ("…" if end < len(flat) else "")})
    return hits[:limit], len(hits)


def page_numbers(pages, count):
    """1-based page numbers of a request: [12], 12, "12", "7-9" or "3,7-9"."""
    if isinstance(pages, bool) or pages is None or pages == "" or pages == []:
        raise DocError("pages: the page numbers to read, e.g. [12] or \"7-9\" "
                       "(the document has %d pages)" % count)
    out = []
    for part in pages if isinstance(pages, list) else [pages]:
        for piece in ([part] if isinstance(part, int) and not isinstance(part, bool)
                      else str(part).split(",")):
            m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", str(piece))
            if not m:
                raise DocError("pages: numbers or ranges like 7-9, not %r" % (piece,))
            first, last = int(m.group(1)), int(m.group(2) or m.group(1))
            if first < 1 or last > count or first > last:
                raise DocError("page %s is outside the document (it has %d pages, "
                               "numbered from 1)" % (m.group(0).strip(), count))
            out.extend(n for n in range(first, last + 1) if n not in out)
    return out


def read_pages(pages, wanted):
    """the text of the wanted pages, bounded per call; says what is left."""
    out, used, left = [], 0, []
    for number in wanted:
        text = pages[number - 1]
        if left or (out and (len(out) >= READ_PAGES_MAX
                             or used + len(text) > READ_CHARS_MAX)):
            left.append(number)
            continue
        entry = {"page": number, "text": text}
        if len(text) > READ_CHARS_MAX - used:
            entry["text"] = text[:max(READ_CHARS_MAX - used, 0)]
            entry["shortened"] = True
        used += len(entry["text"])
        out.append(entry)
    result = {"text": out, "returned": [e["page"] for e in out]}
    if left:
        result["remaining"] = left
        result["note"] = ("only pages %s fit one call; ask for the remaining "
                          "pages in the next call" % result["returned"])
    return result


# ---- which file a reference means ----------------------------------------- #

def safe_name(text):
    """a file-name-safe, stable form of an mpn / LCSC code."""
    name = re.sub(r"[^A-Za-z0-9._+-]", "_", str(text).strip()).strip("._")[:80]
    if not name:
        raise DocError("the part name has no usable characters")
    return name


def attachment_dir(project_dir, thread):
    return os.path.join(common.netloom_paths(project_dir)["attachments"], thread)


def attachments(project_dir, thread):
    """[{name, kind, size, pages?}] of a thread's attachments (pages when cached)."""
    if not thread or not THREAD_RE.fullmatch(str(thread)):
        return []
    folder = attachment_dir(project_dir, thread)
    out = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        ext = os.path.splitext(name)[1].lower()
        path = os.path.join(folder, name)
        if (ext not in IMAGE_TYPES and ext != ".pdf") or os.path.islink(path) \
                or not os.path.isfile(path) or not STORED_NAME_RE.fullmatch(name):
            continue
        entry = {"name": name, "kind": "pdf" if ext == ".pdf" else "image",
                 "size": os.path.getsize(path)}
        if ext == ".pdf":
            try:
                with open(path + CACHE_SUFFIX, encoding="utf-8") as fh:
                    entry["pages"] = len(json.load(fh)["pages"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
        out.append(entry)
    return out


def resolve(project_dir, thread, file, want):
    """absolute path of the document `file` names; want = "pdf" | "image"."""
    if not isinstance(file, str) or not file.strip():
        raise DocError("file: the stored name of an attachment, or a datasheet "
                       "fetched with parts.datasheet")
    file = file.strip()
    prefix = DATASHEET_DIR.replace(os.sep, "/") + "/"
    in_sheets = file.replace("\\", "/").startswith(prefix)
    name = file.replace("\\", "/")[len(prefix):] if in_sheets else file
    if os.path.isabs(file) or ".." in file or "/" in name or "\\" in name \
            or not STORED_NAME_RE.fullmatch(name):
        raise DocError("file must be the stored name of an attachment of this "
                       "thread or a fetched datasheet, not a path")
    ext = os.path.splitext(name)[1].lower()
    if not in_sheets and thread and THREAD_RE.fullmatch(str(thread)):
        path = os.path.join(attachment_dir(project_dir, thread), name)
        if os.path.isfile(path) and not os.path.islink(path) \
                and (ext in IMAGE_TYPES or ext == ".pdf"):
            kind = "pdf" if ext == ".pdf" else "image"
            if kind != want:
                raise DocError("%s is %s: use %s" % (
                    name, "a PDF" if kind == "pdf" else "an image",
                    "doc.search / doc.read" if kind == "pdf" else "doc.view-image"))
            return path
    if want == "pdf":
        import datasheet               # lazy: datasheet imports this module
        try:
            return datasheet.pdf_path(project_dir, name)
        except datasheet.DatasheetError:
            pass
    if in_sheets:
        raise DocError("datasheet %s is not fetched yet: call parts.datasheet first" % name)
    if not thread:
        raise DocError("this run has no chat thread, so there are no attachments; "
                       "for a datasheet call parts.datasheet first")
    names = [a["name"] for a in attachments(project_dir, thread)]
    raise DocError("no document %r here. Attachments of this thread: %s. For a "
                   "datasheet call parts.datasheet first"
                   % (name, ", ".join(names) or "none"))


# ---- the three tools ------------------------------------------------------- #

def call(project_dir, name, arguments, thread=None):
    """one doc.* tool call -> result dict (DocError for every refusal)."""
    file = arguments.get("file")
    if name == "doc.view-image":
        path = resolve(project_dir, thread, file, "image")
        return {"ok": True, "name": os.path.basename(path),
                "type": IMAGE_TYPES[os.path.splitext(path)[1].lower()],
                "size": os.path.getsize(path), "_path": path,
                "note": "the picture itself is only visible to a model that "
                        "receives images (it is attached to the user message "
                        "where the model supports that)"}
    path = resolve(project_dir, thread, file, "pdf")
    doc = document(path)
    pages = doc["pages"]
    result = {"ok": True, "file": os.path.basename(path), "pages": len(pages)}
    if not _has_text(pages):
        result["note"] = NO_TEXT
    if name == "doc.search":
        hits, total = search_pages(pages, arguments.get("query") or "")
        result["hits"] = hits
        if total > len(hits):
            result["more_pages"] = total - len(hits)
        return result
    if name == "doc.read":
        got = read_pages(pages, page_numbers(arguments.get("pages"), len(pages)))
        note = result.get("note")
        result.update(got)
        if note:
            result["note"] = note
        return result
    raise DocError("unknown tool %s" % name)


def schemas():
    ref = ("stored name of an attachment of this thread, or a datasheet from "
           "parts.datasheet (its mpn or the returned file)")

    def tool(name, text, props, required):
        return {"type": "function", "function": {
            "name": name, "description": text,
            "parameters": {"type": "object", "properties": props,
                           "required": required, "additionalProperties": False}}}
    return [
        tool("doc.view-image", "read-only: look at an attached png / jpg of this thread",
             {"file": {"type": "string", "description": "stored name of the image"}}, ["file"]),
        tool("doc.search", "read-only: find the pages of a PDF (attachment or datasheet) "
             "that contain a text; returns 1-based page numbers with a snippet and "
             "the page count. Search first, then doc.read only the pages you need",
             {"file": {"type": "string", "description": ref},
              "query": {"type": "string", "description": "text to find (any case)"}},
             ["file", "query"]),
        tool("doc.read", "read-only: the text of single pages of a PDF (attachment or "
             "datasheet), at most %d pages per call" % READ_PAGES_MAX,
             {"file": {"type": "string", "description": ref},
              "pages": {"description": "1-based pages: [12], [3, 4] or \"7-9\"",
                        "anyOf": [{"type": "array", "items": {"type": "integer"}},
                                  {"type": "string"}, {"type": "integer"}]}},
             ["file", "pages"]),
    ]
