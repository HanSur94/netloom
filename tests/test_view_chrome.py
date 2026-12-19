#!/usr/bin/env python3
"""assert checks for the G1 viewer chrome bundle (python3 tests/test_view_chrome.py).

The pure chrome logic (tab-group map, quick-switch keys, splitter resting
widths, board-side mirror flag) is executed from the page's own CHROME block
under node when available; the rest are static wiring asserts on the
single-file page plus deep-link boot asserts in headless Chrome when present.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "scripts", "netloom", "netloom_page.html")

GROUPS = [("views", ["pcb", "p3d", "sch"]),
          ("analysis", ["drc", "topo", "sim"]),
          ("data", ["datasheet", "bom", "runs", "act", "vers"])]


def chrome_binary():
    cand = os.environ.get("NETLOOM_CHROME")
    if cand:
        return cand
    for name in ("google-chrome", "chromium", "chromium-browser"):
        hit = shutil.which(name)
        if hit:
            return hit
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    return mac if os.path.exists(mac) else None


def dom_dump(chrome, frag):
    """boot the page headless from file:// with a #hash deep link, return the DOM"""
    p = subprocess.run(
        [chrome, "--headless=new", "--disable-gpu", "--use-angle=swiftshader",
         "--enable-unsafe-swiftshader", "--virtual-time-budget=4000",
         "--dump-dom", "file://" + PAGE + frag],
        capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-400:]
    return p.stdout


def main():
    with open(PAGE, encoding="utf-8") as fh:
        html = fh.read()

    # item 1: single activation path — the quick switcher reuses setMode
    assert html.count("function setMode") == 1
    assert 'document.querySelectorAll("#midtabs button[data-m], #viewsw button[data-m]")' in html
    assert "CHROME.vkey(e.key)" in html            # 1..4 keyboard quick switch
    assert html.count('data-m="sch" title=') == 1  # switcher carries the 4 main views

    # item 2: tab groups — markup membership matches the G1 spec, in order
    seg = html.split('id="midtabs"', 1)[1].split('id="midbody"', 1)[0]
    found = []
    for m in re.finditer(r'data-g="([a-z]+)"|data-m="([a-z0-9]+)"', seg):
        gid, mode = m.group(1), m.group(2)
        if gid:
            found.append((gid, []))
        else:
            assert found, "tab outside a group: %s" % mode
            found[-1][1].append(mode)
    assert found == GROUPS, found
    assert 'localStorage.setItem("netloom.ui.grp."' in html
    assert "CHROME.groupOf(m)" in html      # setMode keeps the active tab visible

    # item 3: splitter resting widths (min 240px, far-edge snap) + persistence
    assert "CHROME.sideRest(raw)" in html
    assert 'localStorage.setItem("netloom.ui."+key' in html
    assert "netloom.ui.lw" in html and "netloom.ui.rw" in html

    # item 4: board side — one state, persisted, mirrors render + copper SVGs
    assert 'localStorage.setItem("netloom.ui.boardside"' in html
    assert html.count('data-side="top"') == 1
    assert html.count('data-side="bottom"') == 1
    assert html.count('data-board="1"') == 2       # zp-pcb (render) + zp-cu (copper SVGs)
    assert html.count('<div class="zmw">') == 2
    assert "zmw.mirrored" in html and "scaleX(-1)" in html
    assert 'el.style.transform=mir?"scaleX(-1)"' in html  # board canvas flip (shadow DOM)

    # page pitfall contract: render()'s target ids stay intact
    for _id in ("cu-tabs", "img-cu", "ph-cu", "rd-cu", "cu-cnt", "zp-cu",
                "img-pcb", "zp-pcb"):
        assert 'id="%s"' % _id in html, _id

    # grid shape changed -> netloom.v bump (resets stale view state on load)
    assert 'var edv="4"' in html

    # pure logic executed from the page's own CHROME block
    node = shutil.which("node")
    if not node:
        print("SKIP node asserts (node not found)")
    else:
        block = html.split("/*__CHROME_BEGIN__*/", 1)[1] \
                    .split("/*__CHROME_END__*/", 1)[0]
        checks = """
var a = require("assert");
a.deepStrictEqual(CHROME.GROUPS.map(function(g){return [g.id,g.tabs]}), %s);
a.strictEqual(CHROME.vkey("1"), "sch");
a.strictEqual(CHROME.vkey("2"), "pcb");
a.strictEqual(CHROME.vkey("3"), "bom");
a.strictEqual(CHROME.vkey("4"), "p3d");
a.strictEqual(CHROME.vkey("9"), null);
a.strictEqual(CHROME.vkey("a"), null);
a.strictEqual(CHROME.groupOf("sch"), "views");
a.strictEqual(CHROME.groupOf("sim"), "analysis");
a.strictEqual(CHROME.groupOf("vers"), "data");
a.strictEqual(CHROME.groupOf("nope"), null);
a.strictEqual(CHROME.sideRest(60), 0);      /* far edge: snap collapse */
a.strictEqual(CHROME.sideRest(149), 0);
a.strictEqual(CHROME.sideRest(150), 240);   /* bounce to min */
a.strictEqual(CHROME.sideRest(200), 240);
a.strictEqual(CHROME.sideRest(340), 340);
a.strictEqual(CHROME.sideRest(5000), 620);
a.strictEqual(CHROME.mirrored("bottom"), true);
a.strictEqual(CHROME.mirrored("top"), false);
""" % json.dumps([[g, t] for g, t in GROUPS])
        with tempfile.TemporaryDirectory() as tdir:
            tmp = os.path.join(tdir, "chrome_check.js")
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(block + checks)
            p = subprocess.run([node, tmp], capture_output=True, text=True)
            assert p.returncode == 0, p.stdout + p.stderr

    # runtime wiring in a real browser: deep links activate panes and mirror
    chrome = chrome_binary()
    if not chrome:
        print("SKIP browser asserts (chrome not found)")
    else:
        dom = dom_dump(chrome, "#tab=bom")
        assert 'class="pane mdata on" data-m="bom"' in dom, "bom pane not active"
        assert 'class="vswb on" data-m="bom"' in dom, "quick switcher out of sync"
        dom = dom_dump(chrome, "#tab=p3d&side=bottom")
        assert 'class="pane on" data-m="p3d"' in dom, "digit tab deep link ignored"
        assert dom.count('class="zmw mirrored"') == 2, "render/copper not mirrored"
        assert 'class="bsb on" data-side="bottom"' in dom, "board-side toggle out of sync"
        dom = dom_dump(chrome, "#tab=pcb&groups=data")
        assert 'class="tgroup collapsed" data-g="data"' in dom, "group collapse deep link ignored"
        assert 'class="tgh" aria-expanded="false"' in dom, "group aria state out of sync"

    print("PASS")


if __name__ == "__main__":
    main()
