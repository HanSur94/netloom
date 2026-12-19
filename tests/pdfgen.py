"""make_pdf(texts) -> bytes of a small valid PDF with one text line per page."""


def make_pdf(texts):
    objs = []                                  # object bodies, 1-based ids

    def add(body):
        objs.append(body)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_id = len(objs) + 1 + 2 * len(texts)  # after every page + content pair
    kids = []
    for text in texts:
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = ("BT /F1 12 Tf 72 720 Td (%s) Tj ET" % safe).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        kids.append(add(("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] "
                         "/Contents %d 0 R /Resources << /Font << /F1 %d 0 R >> >> >>"
                         % (pages_id, content, font)).encode()))
    assert len(objs) + 1 == pages_id
    add(("<< /Type /Pages /Count %d /Kids [%s] >>"
         % (len(kids), " ".join("%d 0 R" % k for k in kids))).encode())
    catalog = add(("<< /Type /Catalog /Pages %d 0 R >>" % pages_id).encode())
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, catalog, xref))
    return bytes(out)
