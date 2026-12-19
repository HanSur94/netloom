"""Datasheets of parts, cached in the project: .netloom/datasheets/<mpn>.pdf.

fetch() turns an mpn or LCSC code into a validated PDF (http(s) only, size
cap, PDF magic) with its page text and outline extracted once (doc_tools
keeps them next to the file). search() / read() work on that stored text.
Every safety rule of the download lives here.
"""

import ipaddress
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import doc_tools

SHEET_DIR = doc_tools.DATASHEET_DIR
INDEX_FILE = "index.json"
MAX_BYTES = 50 * 1024 * 1024
TIMEOUT = 30                       # s; the whole download
MAGIC = b"%PDF-"
LCSC_RE = re.compile(r"C\d{1,10}")
FACTS = ("mpn", "manufacturer", "lcsc", "package", "title", "desc", "category",
         "attributes", "datasheet", "url")


class DatasheetError(ValueError):
    """a refusal the user can read; `status` is the HTTP code of the routes."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---- the part behind a name (replaceable in tests) ------------------------- #

def part_detail(code):
    import view_parts
    return view_parts.detail_lcsc(code)


def find_part(mpn, project_dir):
    """LCSC code of the catalogue part with this mpn, or None."""
    import view_parts
    rows = view_parts.search(mpn, "jlcpcb", project_dir).get("results") or []
    # the catalogue also lists entries without a real LCSC code (C99...): they have no detail page
    rows = [r for r in rows if view_parts.LCSC_CODE.fullmatch(str(r.get("lcsc") or ""))]
    want = mpn.strip().lower()
    name = lambda r: str(r.get("mpn") or "").strip().lower()      # noqa: E731
    exact = [r for r in rows if name(r) == want]
    starts = [r for r in rows if name(r).startswith(want)]       # BH1750FVI -> BH1750FVI-TR
    row = (exact or starts or rows or [None])[0]
    return row.get("lcsc") if row else None


def _lookup(project_dir, mpn, lcsc):
    try:
        if not lcsc:
            lcsc = find_part(mpn, project_dir)
            if not lcsc:
                raise DatasheetError("no catalogue part found for %s" % mpn, 404)
        detail = part_detail(lcsc)
    except DatasheetError:
        raise
    except Exception as exc:
        status = getattr(exc, "status", 502)
        if status == 404:
            raise DatasheetError("unknown part %s" % (lcsc or mpn), 404)
        raise DatasheetError("part lookup failed: %s" % str(exc)[:200], 502)
    if not isinstance(detail, dict) or not (detail.get("mpn") or detail.get("lcsc")):
        raise DatasheetError("unknown part %s" % (lcsc or mpn), 404)
    return detail


# ---- download -------------------------------------------------------------- #

def check_url(url):
    """the URL when it is plain http(s) to a public host, else DatasheetError."""
    parts = urllib.parse.urlparse(str(url or ""))
    if parts.scheme not in ("http", "https"):
        raise DatasheetError("datasheet link refused: only http(s) links are "
                             "fetched, not %r" % (parts.scheme or "no scheme"))
    host = (parts.hostname or "").lower()
    if not host:
        raise DatasheetError("datasheet link refused: it names no host")
    local = host == "localhost" or host.endswith(".localhost") or host.endswith(".local")
    try:
        ip = ipaddress.ip_address(host)
        local = local or ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        pass
    if local:
        raise DatasheetError("datasheet link refused: %s is a local address" % host)
    return url


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url):
    """a response object with read(n) (replaceable in tests)."""
    opener = urllib.request.build_opener(_Redirects)
    req = urllib.request.Request(url, headers={"User-Agent": "netloom/v6",
                                               "Accept": "application/pdf,*/*"})
    return opener.open(req, timeout=TIMEOUT)


def download(url, dest):
    """validated PDF at `dest`; on any refusal nothing is left behind."""
    check_url(url)
    folder = os.path.dirname(dest)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        try:
            with os.fdopen(fd, "wb") as out:
                resp = open_url(url)
                try:
                    length = getattr(resp, "headers", None)
                    length = length.get("Content-Length") if length is not None else None
                    if length and str(length).isdigit() and int(length) > MAX_BYTES:
                        raise DatasheetError("datasheet is larger than %d MB"
                                             % (MAX_BYTES >> 20), 413)
                    total, first = 0, True
                    while True:
                        chunk = resp.read(1 << 16)
                        if not chunk:
                            break
                        if first and not chunk.startswith(MAGIC):
                            raise DatasheetError("the datasheet link does not "
                                                 "return a PDF", 415)
                        first = False
                        total += len(chunk)
                        if total > MAX_BYTES:
                            raise DatasheetError("datasheet is larger than %d MB"
                                                 % (MAX_BYTES >> 20), 413)
                        out.write(chunk)
                    if first:
                        raise DatasheetError("the datasheet link returned nothing", 502)
                finally:
                    close = getattr(resp, "close", None)
                    if close:
                        close()
        except DatasheetError:
            raise
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise DatasheetError("datasheet download failed: %s" % str(exc)[:200], 502)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return dest


# ---- the cache ------------------------------------------------------------- #

def sheet_dir(project_dir):
    return os.path.join(project_dir, SHEET_DIR)


def _index(project_dir):
    try:
        with open(os.path.join(sheet_dir(project_dir), INDEX_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_index(project_dir, index):
    folder = sheet_dir(project_dir)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(index, fh, ensure_ascii=False)
        os.replace(tmp, os.path.join(folder, INDEX_FILE))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _key(text):
    return str(text or "").strip().lower()


def _names(mpn, lcsc):
    mpn, lcsc = str(mpn or "").strip(), str(lcsc or "").strip()
    if not mpn and not lcsc:
        raise DatasheetError("give an mpn or an lcsc code")
    if lcsc and not LCSC_RE.fullmatch(lcsc):
        raise DatasheetError("lcsc must look like C7593")
    if len(mpn) > 80 or any(ord(c) < 32 for c in mpn):
        raise DatasheetError("mpn is not a part name")
    return mpn, lcsc


def _result(project_dir, entry):
    path = os.path.join(sheet_dir(project_dir), entry["name"])
    try:
        doc = doc_tools.document(path)
    except doc_tools.DocError as exc:
        raise DatasheetError(str(exc), 422)
    return {"ok": True, "mpn": entry.get("mpn") or "", "lcsc": entry.get("lcsc") or "",
            "file": (SHEET_DIR + "/" + entry["name"]).replace(os.sep, "/"),
            "pages": len(doc["pages"]), "outline": doc["outline"],
            "facts": entry.get("facts") or {}}


def cached(project_dir, mpn=None, lcsc=None):
    """the index entry of an already fetched datasheet, or None."""
    index = _index(project_dir)
    for key in (_key(lcsc), _key(mpn)):
        name = index.get("by", {}).get(key) if key else None
        entry = index.get("sheets", {}).get(name) if name else None
        if entry and os.path.isfile(os.path.join(sheet_dir(project_dir), entry["name"])):
            return entry
    return None


def fetch(project_dir, mpn=None, lcsc=None):
    """{ok, mpn, lcsc, file, pages, outline, facts}; downloads once."""
    mpn, lcsc = _names(mpn, lcsc)
    entry = cached(project_dir, mpn, lcsc)
    if entry:
        return _result(project_dir, entry)
    detail = _lookup(project_dir, mpn, lcsc)
    url = detail.get("datasheet") or ""
    part = str(detail.get("mpn") or mpn or detail.get("lcsc") or lcsc)
    if not url:
        raise DatasheetError("%s has no datasheet link in the catalogue" % part, 404)
    try:
        name = doc_tools.safe_name(part) + ".pdf"
    except doc_tools.DocError as exc:
        raise DatasheetError(str(exc))
    download(url, os.path.join(sheet_dir(project_dir), name))
    facts = {k: detail.get(k) for k in FACTS if detail.get(k)}
    entry = {"name": name, "mpn": part, "lcsc": detail.get("lcsc") or lcsc, "facts": facts}
    index = _index(project_dir)
    index.setdefault("sheets", {})[name] = entry
    for key in {_key(part), _key(mpn), _key(entry["lcsc"])} - {""}:
        index.setdefault("by", {})[key] = name
    _write_index(project_dir, index)
    return _result(project_dir, entry)


def check_pdf(path):
    """DatasheetError unless the local file is a PDF within the size cap."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(len(MAGIC))
    except OSError as exc:
        raise DatasheetError("datasheet file unreadable: %s" % str(exc)[:200])
    if size > MAX_BYTES:
        raise DatasheetError("datasheet is larger than %d MB" % (MAX_BYTES >> 20), 413)
    if head != MAGIC:
        raise DatasheetError("the datasheet is not a PDF", 415)


def store_name(mpn):
    """file name of the cached datasheet of a part."""
    try:
        return doc_tools.safe_name(mpn) + ".pdf"
    except doc_tools.DocError as exc:
        raise DatasheetError(str(exc))


def store(project_dir, mpn, src):
    """copy the local PDF `src` into the cache as the datasheet of `mpn` and index it."""
    mpn = str(mpn or "").strip()
    if not mpn or len(mpn) > 80:
        raise DatasheetError("give the part a name (up to 80 characters)")
    check_pdf(src)
    name = store_name(mpn)
    folder = sheet_dir(project_dir)
    dest = os.path.join(folder, name)
    if os.path.islink(dest):
        raise DatasheetError("bad datasheet name")
    os.makedirs(folder, exist_ok=True)
    if not (os.path.exists(dest) and os.path.samefile(src, dest)):
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as out, open(src, "rb") as fh:
                shutil.copyfileobj(fh, out)
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    index = _index(project_dir)
    entry = index.setdefault("sheets", {}).get(name) or {}
    entry.update(name=name, mpn=mpn)
    entry.setdefault("lcsc", "")
    entry.setdefault("facts", {})
    index["sheets"][name] = entry
    index.setdefault("by", {})[_key(mpn)] = name
    _write_index(project_dir, index)
    return entry


def pdf_path(project_dir, ref):
    """path of the cached PDF an mpn / LCSC code / stored name refers to."""
    ref = str(ref or "").strip()
    if not ref or os.path.isabs(ref) or ".." in ref or "/" in ref or "\\" in ref:
        raise DatasheetError("bad datasheet name")
    entry = cached(project_dir, ref, ref if LCSC_RE.fullmatch(ref) else None)
    try:
        name = entry["name"] if entry else (
            ref if ref.lower().endswith(".pdf") else doc_tools.safe_name(ref) + ".pdf")
    except doc_tools.DocError:
        raise DatasheetError("bad datasheet name")
    path = os.path.join(sheet_dir(project_dir), name)
    if not doc_tools.STORED_NAME_RE.fullmatch(name) or os.path.islink(path) \
            or not os.path.isfile(path):
        raise DatasheetError("datasheet %s is not cached" % ref, 404)
    return path


def search(project_dir, ref, query):
    pages = doc_tools.document(pdf_path(project_dir, ref))["pages"]
    hits, total = doc_tools.search_pages(pages, query)
    return {"pages": len(pages), "hits": hits, "total": total}


def read(project_dir, ref, pages):
    texts = doc_tools.document(pdf_path(project_dir, ref))["pages"]
    out = doc_tools.read_pages(texts, doc_tools.page_numbers(pages, len(texts)))
    out["pages"] = len(texts)
    return out
