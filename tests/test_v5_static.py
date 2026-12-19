#!/usr/bin/env python3
"""assert checks for the v5 static dir helper (python3 tests/test_v5_static.py)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402


def main():
    # the shipped v5 shell resolves to exactly the three allowlisted files
    got = ev.v5_static_files()
    assert [name for name, _ in got] == ["index.html", "app.js", "app.css"]
    root = os.path.realpath(ev.V5_DIR)
    for name, path in got:
        assert os.path.dirname(path) == root
        assert os.path.basename(path) == name
        assert os.path.isfile(path)
    assert all("/" not in n and "\\" not in n for n in ev.V5_FILES)

    d = tempfile.mkdtemp()
    open(os.path.join(d, "index.html"), "w").close()
    open(os.path.join(d, "app.js"), "w").close()
    outside = os.path.join(tempfile.mkdtemp(), "app.css")
    open(outside, "w").close()
    os.symlink(outside, os.path.join(d, "app.css"))     # escapes the static dir
    open(os.path.join(d, "evil.js"), "w").close()       # not on the allowlist

    # missing files are skipped; anything resolving outside the dir is refused
    got = dict(ev.v5_static_files(d))
    assert set(got) == {"index.html", "app.js"}, got
    assert got["index.html"] == os.path.join(os.path.realpath(d), "index.html")
    # the chat offers the three-way apply choice, not the old checkbox
    html = open(os.path.join(ev.V5_DIR, "index.html")).read()
    js = open(os.path.join(ev.V5_DIR, "app.js")).read()
    assert 'id="chat-auto"' not in html and "#chat-auto" not in js
    for v in ("review", "small", "all"):
        assert 'option value="%s"' % v in html, v
    assert "apply_mode" in js and "auto_apply" not in js
    print("PASS")


if __name__ == "__main__":
    main()
