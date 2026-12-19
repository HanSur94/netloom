"""GET /files.json must not list the viewer's own .netloom/ state folder."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402


def test_files_json_hides_the_netloom_state_folder(tmp_path):
    (tmp_path / "a.kicad_pcb").write_text("x")
    (tmp_path / "sim").mkdir()
    (tmp_path / "sim" / "d.cir").write_text("x")
    state = tmp_path / ".netloom"
    (state / "workflow").mkdir(parents=True)
    (state / "chat.jsonl").write_text("{}")
    (state / "lock").write_text("1")
    (state / "workflow" / "run.json").write_text("{}")
    sent = {}
    fake = SimpleNamespace(
        viewer=SimpleNamespace(project_dir=str(tmp_path)),
        _json=lambda code, body: sent.update(code=code, body=body))
    ev.Handler.handle_files(fake)
    paths = [f["path"] for f in sent["body"]["files"]]
    assert "a.kicad_pcb" in paths and "sim/d.cir" in paths
    assert not any(p == ".netloom" or p.startswith(".netloom/") for p in paths)


def test_run_in_snippet_lives_in_a_folder_of_its_own():
    """A shared temp dir with many entries made every import in a snippet crawl."""
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "netloom"))
    import common
    proc = common.run_in(sys.executable, "import os, sys\nprint(sorted(os.listdir(sys.path[0])))\n")
    assert proc.stdout.strip() == "['snippet.py']", proc.stdout + proc.stderr
