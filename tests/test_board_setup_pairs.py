"""Board setup: confirmed differential pairs live as Netloom-marked rules in <board>.kicad_dru."""

import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, HERE)

import board_dru  # noqa: E402
import board_rules  # noqa: E402
import board_setup as bs  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_commands  # noqa: E402
import view_outline  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "usb_pair")
PCB, DRU = "usb_pair.kicad_pcb", "usb_pair.kicad_dru"
USER = '# my own rule\n(rule "keep me"   (condition "A.NetClass == \'USB\'")\n  (constraint clearance (min 0.3)))\n'


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    root = str(tmp_path / "p")
    shutil.copytree(FIXTURE, root)
    return root


def dru(proj):
    path = os.path.join(proj, DRU)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def save(proj, patch):
    return view_outline.setup_post({"file": PCB, "patch": patch}, proj)


def confirmed(proj):
    return view_outline.setup_get(proj, PCB)["setup"]["diff_pairs"]["confirmed"]


def test_get_reports_candidates_and_no_confirmed(proj):
    pairs = view_outline.setup_get(proj, PCB)["setup"]["diff_pairs"]
    assert pairs["candidates"] == [{"base": "USB_D", "positive": "USB_D+", "negative": "USB_D-"}]
    assert pairs["confirmed"] == []


def test_confirming_writes_one_marked_rule_with_class_gap_and_defaults(proj):
    save(proj, {"pairs": [{"base": "USB_D"}]})
    text = dru(proj)
    assert text.startswith("(version 1)")
    assert text.count("# netloom-diff-pair: USB_D\n") == 1
    assert "A.inDiffPair('USB_D')" in text
    assert "(constraint diff_pair_gap (opt 0.15mm))" in text   # the USB class gap
    assert "(constraint diff_pair_uncoupled (max 5mm))" in text
    assert "(constraint skew (max 0.5mm))" in text
    assert board_dru.read(text) == [{"base": "USB_D", "gap": 0.15, "uncoupled_max": 5.0, "skew_max": 0.5}]
    assert confirmed(proj) == [{"base": "USB_D", "gap": 0.15, "uncoupled_max": 5.0, "skew_max": 0.5,
                                "positive": "USB_D+", "negative": "USB_D-"}]


def test_values_in_the_patch_replace_the_defaults(proj):
    save(proj, {"pairs": [{"base": "USB_D", "gap": 0.3, "uncoupled_max": 2, "skew_max": 0.1}]})
    row = confirmed(proj)[0]
    assert (row["gap"], row["uncoupled_max"], row["skew_max"]) == (0.3, 2.0, 0.1)


def test_pairs_can_be_given_by_their_nets(proj):
    save(proj, {"pairs": [{"positive": "USB_D+", "negative": "USB_D-"}]})
    assert confirmed(proj)[0]["base"] == "USB_D"


def test_user_rules_survive_every_write_and_a_pair_is_written_once(proj):
    path = os.path.join(proj, DRU)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("(version 1)\n" + USER)
    save(proj, {"pairs": [{"base": "USB_D"}]})
    assert USER in dru(proj)
    first = dru(proj)
    save(proj, {"pairs": [{"base": "USB_D"}]})
    assert dru(proj) == first and USER in first
    assert first.count("netloom-diff-pair") == 1
    save(proj, {"pairs": []})
    assert dru(proj) == "(version 1)\n" + USER + "\n"


def test_an_unmarked_rule_with_the_same_name_is_never_touched(proj):
    same = '(rule "netloom diff pair USB_D"\n  (constraint clearance (min 0.4mm)))\n'
    with open(os.path.join(proj, DRU), "w", encoding="utf-8") as fh:
        fh.write("(version 1)\n" + same)
    save(proj, {"pairs": [{"base": "USB_D"}]})
    assert same in dru(proj) and dru(proj).count("# netloom-diff-pair") == 1
    save(proj, {"pairs": []})
    assert same in dru(proj) and "# netloom-diff-pair" not in dru(proj)


def test_removing_a_pair_removes_only_its_block():
    one = {"base": "A", "gap": 0.2, "uncoupled_max": 5, "skew_max": 0.5}
    two = dict(one, base="B")
    text = "(version 1)\n" + USER
    both = board_dru.rewrite(text, [one, two])
    assert [p["base"] for p in board_dru.read(both)] == ["A", "B"]
    only_b = board_dru.rewrite(both, [two])
    assert [p["base"] for p in board_dru.read(only_b)] == ["B"]
    assert USER in only_b and board_dru.rewrite(only_b, [two]) == only_b


def test_removing_through_the_patch_empties_the_confirmed_list(proj):
    save(proj, {"pairs": [{"base": "USB_D"}]})
    save(proj, {"pairs": []})
    assert confirmed(proj) == [] and "USB_D" not in dru(proj)


@pytest.mark.parametrize("pair,word", [
    ({"positive": "USB_D+", "negative": "USB_X-", "base": "USB_D"}, "USB_X-"),
    ({"base": "NOPE"}, "NOPE+"),
    ({"base": "USB_D", "colour": 1}, "unknown field"),
    ({"base": "USB_D", "gap": -1}, "gap"),
    ({"base": "USB_D", "skew_max": 1e6}, "skew_max"),
    ({"base": "US'B"}, "base"),
    ({}, "base name"),
])
def test_bad_pairs_are_refused_and_write_nothing(proj, pair, word):
    with pytest.raises(api.ApiError) as exc:
        save(proj, {"pairs": [pair]})
    assert exc.value.code == 400 and word in str(exc.value)
    assert dru(proj) is None


def rename_nets(proj, mapping):
    path = os.path.join(proj, PCB)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    for old, new in mapping.items():
        text = text.replace('"%s"' % old, '"%s"' % new)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def test_the_condition_uses_the_base_kicad_derives_for_p_n_nets(proj):
    rename_nets(proj, {"USB_D+": "USB_D_P", "USB_D-": "USB_D_N"})
    save(proj, {"pairs": [{"base": "USB_D"}]})
    text = dru(proj)
    assert "# netloom-diff-pair: USB_D\n" in text           # Netloom's own key stays
    assert "A.inDiffPair('USB_D_')" in text and "inDiffPair('USB_D')" not in text
    assert [c["base"] for c in confirmed(proj)] == ["USB_D"]


def test_pairs_kicad_cannot_recognise_are_refused(proj):
    rename_nets(proj, {"USB_D+": "usb_d_p", "USB_D-": "usb_d_n"})
    with pytest.raises(api.ApiError) as exc:
        save(proj, {"pairs": [{"base": "usb_d"}]})
    assert exc.value.code == 400 and "KiCad" in str(exc.value)
    assert dru(proj) is None


def test_kicad_base():
    assert board_dru.kicad_base("A+", "A-") == "A"
    assert board_dru.kicad_base("CLK_P", "CLK_N") == "CLK_"
    assert board_dru.kicad_base("XP", "XN") == "X"
    assert board_dru.kicad_base("clk_p", "clk_n") is None
    assert board_dru.kicad_base("A_P", "B_N") is None


def test_a_refused_patch_leaves_an_existing_dru_alone(proj):
    with open(os.path.join(proj, DRU), "w", encoding="utf-8") as fh:
        fh.write("(version 1)\n" + USER)
    with pytest.raises(api.ApiError):
        save(proj, {"pairs": [{"base": "NOPE"}]})
    assert dru(proj) == "(version 1)\n" + USER


def test_a_dry_model_validates_but_writes_no_dru(proj):
    model = pcb_model.PcbModel(os.path.join(proj, PCB))
    model._dry = True
    bs.apply(model, {"pairs": [{"base": "USB_D"}]})
    assert dru(proj) is None
    with pytest.raises(bs.SetupError, match="NOPE"):
        bs.apply(model, {"pairs": [{"base": "NOPE"}]})


def test_confirming_neither_drops_a_rule_nor_blocks_routing(proj):
    save(proj, {"pairs": [{"base": "USB_D"}]})
    rs = board_rules.rules_for(proj)
    assert rs.dropped == []
    assert rs.summary(["USB_D+", "USB_D-"])["approx"] is False
    m = view_commands._model("pcb", os.path.join(proj, PCB), proj)
    view_commands._route_check(m, proj, [], False)      # raises CommandError when refused


def test_a_user_clearance_rule_still_resolves_next_to_ours(proj):
    with open(os.path.join(proj, DRU), "w", encoding="utf-8") as fh:
        fh.write("(version 1)\n" + USER)
    save(proj, {"pairs": [{"base": "USB_D"}]})
    rs = board_rules.rules_for(proj)
    assert rs.dropped == []
    assert rs.clearance("USB_D+") == 0.3


def test_an_unmarked_skew_rule_is_still_dropped(proj):
    with open(os.path.join(proj, DRU), "w", encoding="utf-8") as fh:
        fh.write('(version 1)\n(rule "mine" (constraint skew (max 1mm)))\n')
    save(proj, {"pairs": [{"base": "USB_D"}]})
    rs = board_rules.rules_for(proj)
    assert [n for n, _ in rs.dropped] == ["mine"]
    assert rs.summary(["USB_D+"])["approx"] is True


def _set_usb_gap(proj, gap):
    classes = view_outline.setup_get(proj, PCB)["setup"]["classes"]
    for c in classes:
        if c["name"] == "USB":
            c["diff_pair_gap"] = gap
    return save(proj, {"classes": classes})


def test_a_class_gap_change_moves_the_pair_that_followed_it(proj):
    save(proj, {"pairs": [{"base": "USB_D"}]})
    res = _set_usb_gap(proj, 0.3)
    assert "diff_pairs" in res["result"]["changed"]
    assert confirmed(proj)[0]["gap"] == 0.3
    assert "(constraint diff_pair_gap (opt 0.3mm))" in dru(proj)


def test_a_pair_with_its_own_gap_keeps_it_when_the_class_changes(proj):
    save(proj, {"pairs": [{"base": "USB_D", "gap": 0.2}]})
    res = _set_usb_gap(proj, 0.3)
    assert "diff_pairs" not in res["result"]["changed"]
    assert confirmed(proj)[0]["gap"] == 0.2
