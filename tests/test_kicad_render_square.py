"""square_svg pads a non-square SVG so qlmanage's square thumbnail cuts nothing."""
import os
import sys
import xml.dom.minidom

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))
import kicad_render  # noqa: E402


def test_square_svg_centres_and_keeps_whole_sheet():
    src = ('<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" '
           'width="1600" height="1131" viewBox="0 0 297 210"><g/></svg>\n')
    out = kicad_render.square_svg(src, 1600)
    dom = xml.dom.minidom.parseString(out)
    outer = dom.documentElement
    assert (outer.getAttribute("width"), outer.getAttribute("height")) == ("1600", "1600")
    inner = outer.getElementsByTagName("svg")[0]
    assert float(inner.getAttribute("width")) == 1600
    assert abs(float(inner.getAttribute("height")) - 1131) < 1
    assert abs(float(inner.getAttribute("y")) - (1600 - 1131) / 2) < 1
    assert inner.getAttribute("viewBox") == "0 0 297 210"
