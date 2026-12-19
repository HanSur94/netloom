#!/usr/bin/env python3
"""Start netloom on a throwaway copy of the sample project (for the
Playwright suite): usage serve.py PORT. The copy lives in a temp dir so the
tests can edit freely; it is removed when the server exits."""

import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _tiny_pdf():
    """A valid one-page PDF (A6, one line of text) with a correct xref table."""
    stream = b"BT /F1 18 Tf 20 100 Td (netloom e2e) Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 298 420] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "8811"
    # never touch the developer's real settings file from a test run
    if "NETLOOM_SETTINGS_PATH" not in os.environ:
        settings = os.path.join(tempfile.mkdtemp(prefix="netloom-e2e-settings-"), "settings.json")
        os.environ["NETLOOM_SETTINGS_PATH"] = settings
        # the test server has no LLM key: its chat goes to Hermes, as the settings name it;
        # web access is on (BoardRepo links open), but the cache below holds every board
        with open(settings, "w", encoding="utf-8") as fh:
            fh.write('{"agent": {"backend": "hermes", "web": {"enabled": true}}}')
    proj = tempfile.mkdtemp(prefix="netloom-e2e-")
    sample = os.path.join(REPO, "samples", "rc_led")
    # files only: a sample that was opened in the app has a .netloom/ folder
    sample_files = [n for n in os.listdir(sample) if os.path.isfile(os.path.join(sample, n))]
    for name in sample_files:
        shutil.copy(os.path.join(sample, name), proj)
    # a board whose D1 names a 3D model that does not exist (stand-in box)
    with open(os.path.join(proj, "rc_led.kicad_pcb"), encoding="utf-8") as fh:
        board = fh.read().replace("LED_0805_2012Metric.step", "NoSuchModel.step")
    with open(os.path.join(proj, "nomodel.kicad_pcb"), "w", encoding="utf-8") as fh:
        fh.write(board)
    # boards for the outline, autoplace and autorouter tests: the sample without
    # its copper (and, for `bare`, without its outline). No project file of
    # their own, so the project keeps exactly one .kicad_pro.
    sys.path.insert(0, os.path.join(REPO, "scripts", "netloom"))
    import pcb_model
    for name, drop_outline in (("unrouted.kicad_pcb", False), ("bare.kicad_pcb", True)):
        path = os.path.join(proj, name)
        shutil.copy(os.path.join(REPO, "samples", "rc_led", "rc_led.kicad_pcb"), path)
        model = pcb_model.PcbModel.load(path)
        items = model.items()
        model.delete_items([i["uuid"] for i in items["segments"] + items["vias"]]
                           + [g["uuid"] for g in items["graphics"]
                              if drop_outline and g["layer"] == "Edge.Cuts"])
        for extra in (path + ".bak",):
            if os.path.exists(extra):
                os.remove(extra)
    # sheets for the auto-connect and cleanup tests, in a folder that sorts last
    # so the project's own sheet stays the first one everywhere
    os.makedirs(os.path.join(proj, "zz_samples"))
    for folder, name in (("i2c_sensor", "i2c_sensor.kicad_sch"), ("cleanup", "cleanup.kicad_sch")):
        shutil.copy(os.path.join(REPO, "samples", folder, name), os.path.join(proj, "zz_samples"))
    os.makedirs(os.path.join(proj, "sim"))
    shutil.copy(os.path.join(REPO, "samples", "spice", "rc_lowpass.cir"), os.path.join(proj, "sim"))
    # files for the Files tab: a diagram, a render and a (hidden) footprint cache
    os.makedirs(os.path.join(proj, "docs", "diagrams"))
    with open(os.path.join(proj, "docs", "diagrams", "overview.mmd"), "w", encoding="utf-8") as fh:
        fh.write("flowchart LR\n  A[Supply] --> B[RC filter]\n")
    os.makedirs(os.path.join(proj, "renders"))
    with open(os.path.join(proj, "renders", "board-top.png"), "wb") as fh:
        fh.write(bytes.fromhex(                        # a 1x1 PNG
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000d49444154789c6360f8cfc0f01f0005000201a5f645400000000049454e44ae426082"))
    os.makedirs(os.path.join(proj, "reports"))     # a folder that counts as Outputs
    with open(os.path.join(proj, "reports", "summary.pdf"), "wb") as fh:
        fh.write(_tiny_pdf())
    with open(os.path.join(proj, "fp-info-cache"), "w", encoding="utf-8") as fh:
        fh.write("0\n")
    # a second project for the project pane
    other = os.path.join(tempfile.mkdtemp(prefix="netloom-e2e-other-"), "other_board")
    os.makedirs(other)
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb"):
        shutil.copy(os.path.join(REPO, "samples", "rc_led", name), os.path.join(other, "other.%s" % name.split(".")[-1]))
    # a project with a schematic and no board (Update PCB offers to create it);
    # R1 has no footprint, so the create dialog lists it
    # (a folder of its own: the project pane filters on the path, and "other" must match one project)
    bare = os.path.join(tempfile.mkdtemp(prefix="netloom-e2e-bare-"), "noboard_proj")
    os.makedirs(bare)
    for name in sample_files:
        if not name.endswith(".kicad_pcb"):
            shutil.copy(os.path.join(REPO, "samples", "rc_led", name), os.path.join(bare, name.replace("rc_led", "noboard")))
    sch_path = os.path.join(bare, "noboard.kicad_sch")
    with open(sch_path, encoding="utf-8") as fh:
        text = fh.read().replace('"Resistor_SMD:R_0805_2012Metric"', '""')
    with open(sch_path, "w", encoding="utf-8") as fh:
        fh.write(text)
    # the version-history question is answered up front: its dialog would
    # cover the page in every test that does not exercise it
    import view_git
    if view_git.available():
        for folder in (proj, other, bare):
            view_git.answer(folder, "yes")
    # where new projects are created (the first root): empty, at a path the tests know
    newbase = os.path.join(tempfile.gettempdir(), "netloom-e2e-newprojects-%s" % port)
    shutil.rmtree(newbase, ignore_errors=True)
    os.makedirs(newbase)
    env = dict(os.environ, NETLOOM_ROOTS=":".join((newbase, proj, os.path.dirname(other), os.path.dirname(bare))),
               NETLOOM_NO_DISPATCH="1")        # chat: never create real Hermes kanban cards
    # the autorouter panel routes with a stand-in that needs no Freerouting: it
    # leaves the session of a real run at once and then takes its time
    env.update(NETLOOM_FREEROUTING=os.path.join(REPO, "tests", "standin_router.py"),
               STANDIN_EARLY="1", STANDIN_SLEEP="2", STANDIN_LINES="4")
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        env.pop(key, None)                # and never call a real LLM
    # a temp copy of the recorded BoardRepo cache (scottbez1/smartknob): a test that clones
    # from it or empties it leaves the fixture alone, and nothing reads ~/.netloom
    cache = os.path.join(tempfile.mkdtemp(prefix="netloom-e2e-boardrepo-"), "cache")
    shutil.copytree(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "boardrepo"), cache)
    # a clone with a git repository needs the user's identity, which a CI machine may lack
    env.update(GIT_AUTHOR_NAME="Netloom E2E", GIT_AUTHOR_EMAIL="e2e@netloom.invalid")
    os.environ.update(env)
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        os.environ.pop(key, None)         # (the server now runs in this process, not in a child with `env`)
    import view_projects
    view_projects.CACHE_ROOT = cache
    import netloom
    sys.exit(netloom.main([proj, port]))


if __name__ == "__main__":
    main()
