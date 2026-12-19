"""The category filter of the parts search (part_search + /api/v1/parts/search)."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import part_search  # noqa: E402
import view_parts  # noqa: E402

ROWS = [
    {"lcsc": "C1", "category": "Low Drop Out Regulators (LDO)", "stock": 5},
    {"lcsc": "C2", "category": "Linear Regulators", "stock": 5},
    {"lcsc": "C3", "category": "Switching Regulators", "stock": 5},
    {"lcsc": "C4", "category": None, "stock": 5},
    {"lcsc": "C5", "stock": 5},
    {"lcsc": "C6", "category": "", "stock": 5},
]


def test_clean_filters_keeps_category_and_drops_blank():
    assert part_search.clean_filters(category="Low Drop") == {"category": "Low Drop"}
    assert part_search.clean_filters(category="  Low Drop ") == {"category": "Low Drop"}
    assert part_search.clean_filters(category="") == {}
    assert part_search.clean_filters(category="   ") == {}


def test_clean_filters_rejects_long_category():
    with pytest.raises(ValueError, match="category"):
        part_search.clean_filters(category="x" * 65)
    with pytest.raises(view_parts.PartsError) as err:
        view_parts.filters_of({"category": ["x" * 65]})
    assert err.value.code == 400


def test_filter_rows_matches_category_substring_case_insensitive():
    got = part_search.filter_rows(ROWS, category="low drop")
    assert [r["lcsc"] for r in got] == ["C1"]


def test_filter_rows_positional_callers_unchanged():
    rows = [{"stock": 3, "package": "SOT-23"}, {"stock": 0, "package": "SOT-23"}]
    assert part_search.filter_rows(rows, 1, "sot") == rows[:1]


@pytest.fixture
def catalogues(monkeypatch):
    rows = [dict(r, source="x") for r in ROWS]

    def found(*_a, **_k):
        return {"total": len(rows), "results": list(rows)}

    for name in ("search_jlcpcb", "search_digikey", "search_kicad"):
        monkeypatch.setattr(view_parts, name, found)


@pytest.mark.parametrize("source", ["jlcpcb", "digikey"])
def test_endpoint_narrows_by_category(catalogues, source):
    out = view_parts.get("/api/v1/parts/search",
                         {"q": ["LDO"], "source": [source], "category": ["low drop"]}, ROOT)
    assert [r["lcsc"] for r in out["results"]] == ["C1"]
    assert out["total"] == 1
    assert out["filters"] == {"category": "low drop"}


def test_endpoint_kicad_ignores_category(catalogues):
    plain = view_parts.get("/api/v1/parts/search", {"q": ["LDO"], "source": ["kicad"]}, ROOT)
    narrowed = view_parts.get("/api/v1/parts/search",
                              {"q": ["LDO"], "source": ["kicad"], "category": ["low drop"]}, ROOT)
    assert narrowed["results"] == plain["results"]
    assert len(narrowed["results"]) == len(ROWS)
