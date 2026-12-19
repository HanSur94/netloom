"""Firmware run against a real LabWired (skipped when none is found): the
samples/rc_led circuit with the LabWired Arduino Mega 2560 fixture
(tests/data/labwired, see its README for the upstream version)."""

import os
import re
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import firmware_run as fr  # noqa: E402
from test_firmware_run_build import needs_tools  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led")
FIXTURE = os.path.join(HERE, "data", "labwired", "arduino-mega-2560-io.elf")
READING = re.compile(r"k=(\d+)\s+a8=(\d+)")

pytestmark = [
    pytest.mark.skipif(not common.labwired()["available"],
                       reason="labwired not found (put it on PATH or set NETLOOM_LABWIRED)"),
    needs_tools,
]


def test_rc_led_run_reads_led_node_on_adc8(tmp_path):
    proj = tmp_path / "rc_led"
    shutil.copytree(SAMPLE, proj)
    shutil.copy(FIXTURE, proj / "mega.elf")

    chips = fr.list_chips()
    assert chips["ok"], chips
    setup = fr.validate_setup({
        "elf": "mega.elf", "chip": "atmega2560",
        "reference": "U1",  # the sample has no MCU symbol: nothing to leave out
        "coupling_step": 10e-6, "run_length": 1.5,
        "pins": [{"pad": "pb7", "drives": "+3V3", "high": 5.0},
                 {"reads": "/LED_A", "adc": 8}],
    }, str(proj), chips["chips"])

    res = fr.run(str(proj), "rc_led.kicad_sch", setup)
    assert res["ok"] is True, res

    readings = [(int(k), int(a8)) for k, a8 in READING.findall(res["serial_text"])]
    at_pb7 = [a8 for k, a8 in readings if k == 6]
    assert at_pb7, "no k=6 line in serial output: %r" % res["serial_text"]
    assert all(a8 == 141 for a8 in at_pb7), readings
    assert all(a8 == 0 for k, a8 in readings if k != 6), readings

    # the sample in the repository stays untouched
    assert not os.path.exists(os.path.join(SAMPLE, "sim"))
