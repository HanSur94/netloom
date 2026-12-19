"""scripts/install.sh, run against stub brew/uv/curl/... on PATH and a temporary HOME.

No Homebrew, network or macOS is needed: every external command the script calls is a stub that
logs its call to $STUB_LOG. Each test gets its own copy of the repository files the script reads,
so a full run never touches the real checkout.
"""
import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT_SRC = REPO / "scripts" / "install.sh"
FR_SHA = "f6f51bb02245e8e717f9359bd260cc9c5c0b1bc0acc8b7cb2cd5b8ffeb5de3c7"
FAKE_PREFIX = "/opt/fake-brew-prefix-7731"
GOOD_JAR = b"GOOD-FREEROUTING-JAR"

# Only calls that change something; read-only probes (brew --prefix, brew bundle check,
# launchctl print, uname) are logged as well but are not in this list.
MUTATING = (
    "brew bundle install",
    "uv venv",
    "uv pip",
    "curl ",
    "npm ",
    "launchctl bootstrap",
    "launchctl bootout",
    "open ",
)


def _write(path, text, mode=0o755):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def _jre_tarball():
    """A tarball shaped like Adoptium's macOS JRE: <top>/Contents/Home/bin/java."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"#!/bin/sh\necho \"stub-java $*\" >> \"$STUB_LOG\"\n"
        info = tarfile.TarInfo("jdk-25.0.1+9-jre/Contents/Home/bin/java")
        info.size = len(data)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def env(tmp_path):
    """Sandbox: copy of the repo files, stub dir, HOME, and a dict with run()."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT_SRC, repo / "scripts" / "install.sh")
    for name in ("Brewfile", "requirements-mcp.txt", "requirements-pdf.txt", "requirements-dxf.txt"):
        shutil.copy(REPO / name, repo / name)
    (repo / "web").mkdir()
    (repo / "web" / "package.json").write_text("{}")
    home = tmp_path / "home"
    home.mkdir()
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "jar").write_bytes(GOOD_JAR)
    (fixtures / "jre.tar.gz").write_bytes(_jre_tarball())
    log = tmp_path / "stub.log"
    log.write_text("")
    state = tmp_path / "state"
    state.mkdir()

    _write(stubs / "uname", '#!/bin/sh\n[ "$1" = "-m" ] && { echo arm64; exit 0; }\n'
           'echo "${STUB_UNAME:-Darwin}"\n')
    _write(stubs / "brew", f"""#!/bin/sh
if [ "$1" = "--prefix" ]; then echo "brew $*" >> "$STUB_LOG"; echo {FAKE_PREFIX}; exit 0; fi
if [ "$1" = "bundle" ] && [ "$2" = "check" ]; then
  echo "brew bundle check" >> "$STUB_LOG"; [ -f "$STUB_STATE/bundled" ]; exit $?
fi
if [ "$1" = "bundle" ]; then echo "brew bundle install $*" >> "$STUB_LOG"; touch "$STUB_STATE/bundled"; exit 0; fi
echo "brew $*" >> "$STUB_LOG"
""")
    _write(stubs / "uv", """#!/bin/sh
if [ "$1" = "venv" ]; then
  echo "uv venv $*" >> "$STUB_LOG"
  for last; do :; done
  mkdir -p "$last/bin"; printf '#!/bin/sh\\n' > "$last/bin/python"; chmod +x "$last/bin/python"; exit 0
fi
echo "uv pip $*" >> "$STUB_LOG"
[ -n "$STUB_UV_PIP_FAIL" ] && exit 1
exit 0
""")
    _write(stubs / "curl", """#!/bin/sh
echo "curl $*" >> "$STUB_LOG"
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; -*) ;; *) url="$1" ;; esac
  shift
done
case "$url" in
  *freerouting*.jar) cp "$STUB_FIXTURES/${STUB_JAR_FIXTURE:-jar}" "$out" ;;
  *adoptium*) cp "$STUB_FIXTURES/jre.tar.gz" "$out" ;;
  http://127.0.0.1:*) exit 0 ;;
  *) exit 22 ;;
esac
""")
    # sha256: GOOD_JAR hashes to the pinned value, anything else to a different one.
    _write(stubs / "shasum", f"""#!/bin/sh
f="${{3:--}}"
if [ "$(cat "$f")" = "{GOOD_JAR.decode()}" ]; then echo "{FR_SHA}  $f"; else echo "{'0' * 64}  $f"; fi
""")
    _write(stubs / "npm", """#!/bin/sh
echo "npm $*" >> "$STUB_LOG"
case "$*" in
  *"run build"*) mkdir -p "$STUB_REPO/web/dist"; echo "<html>" > "$STUB_REPO/web/dist/index.html" ;;
esac
""")
    _write(stubs / "launchctl", """#!/bin/sh
echo "launchctl $*" >> "$STUB_LOG"
case "$1" in
  print) [ -f "$STUB_STATE/loaded" ]; exit $? ;;
  bootstrap) touch "$STUB_STATE/loaded" ;;
esac
exit 0
""")
    _write(stubs / "open", '#!/bin/sh\necho "open $*" >> "$STUB_LOG"\n')

    base = {
        "HOME": str(home),
        "PATH": f"{stubs}:/usr/bin:/bin",
        "STUB_LOG": str(log),
        "STUB_STATE": str(state),
        "STUB_FIXTURES": str(fixtures),
        "STUB_REPO": str(repo),
    }

    def run(*args, **over):
        e = dict(base)
        e.update(over)
        return subprocess.run(
            ["/bin/bash", str(repo / "scripts" / "install.sh"), *args],
            env=e, capture_output=True, text=True, cwd=str(tmp_path),
        )

    def calls():
        return log.read_text().splitlines()

    return {"run": run, "calls": calls, "home": home, "repo": repo, "stubs": stubs,
            "fixtures": fixtures, "base": base, "log": log}


def snapshot(root):
    out = {}
    for p in sorted(Path(root).rglob("*")):
        st = p.stat()
        out[str(p)] = (st.st_mode, st.st_size, p.read_bytes() if p.is_file() else None)
    return out


def mutating(calls):
    return [c for c in calls if c.startswith(MUTATING)]


def test_brewfile_lists_the_tools_unpinned():
    lines = [ln.strip() for ln in (REPO / "Brewfile").read_text().splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert sorted(lines) == ['brew "ngspice"', 'brew "node"', 'brew "uv"', 'cask "kicad"']


def test_dry_run_prints_steps_in_order_and_changes_nothing(env):
    before_home = snapshot(env["home"])
    before_repo = snapshot(env["repo"])
    r = env["run"]("--dry-run")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    markers = [
        "brew bundle",
        "Python venv",
        str(env["home"] / ".venvs" / "netloom"),
        "Python 3.12",
        "requirements-mcp",
        "requirements-pdf",
        "requirements-dxf",
        "Freerouting 2.5.0",
        FR_SHA,
        "web build",
        "LaunchAgent com.netloom.server on port 8765",
        "open http://127.0.0.1:8765/",
    ]
    pos = -1
    for m in markers:
        nxt = out.find(m, pos + 1)
        assert nxt > pos, f"{m!r} missing or out of order in:\n{out}"
        pos = nxt
    assert mutating(env["calls"]()) == []
    assert snapshot(env["home"]) == before_home
    assert snapshot(env["repo"]) == before_repo


def test_dry_run_plist(env):
    r = env["run"]("--dry-run")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    home = str(env["home"])
    assert "<string>com.netloom.server</string>" in out
    args = [
        f"<string>{home}/.venvs/netloom/bin/python</string>",
        f"<string>{env['repo']}/scripts/netloom/netloom.py</string>",
        f"<string>{home}/Netloom</string>",
        "<string>8765</string>",
        "<string>--fixed-port</string>",
    ]
    pos = out.index("<key>ProgramArguments</key>")
    for a in args:
        nxt = out.find(a, pos)
        assert nxt >= pos, f"{a} missing/out of order"
        pos = nxt
    for key in ("RunAtLoad", "KeepAlive"):
        assert f"<key>{key}</key>\n  <true/>" in out
    path_key = out.index("<key>PATH</key>")
    path = out[path_key:].split("<string>")[1].split("</string>")[0]
    entries = path.split(":")
    assert entries[0] == f"{FAKE_PREFIX}/bin"
    assert f"{home}/bin" in entries
    assert path.endswith("/usr/bin:/bin:/usr/sbin:/sbin")


def test_linux_exits_2_with_docker_pointer(env):
    r = env["run"]("--dry-run", STUB_UNAME="Linux")
    assert r.returncode == 2
    assert "install.sh is for macOS; on Linux use docker/ (see README)" in r.stdout + r.stderr
    assert mutating(env["calls"]()) == []


def test_missing_brew_prints_homebrew_command_and_runs_nothing(env):
    (env["stubs"] / "brew").unlink()
    r = env["run"]()
    assert r.returncode != 0
    msg = r.stdout + r.stderr
    assert "https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh" in msg
    assert env["calls"]() == []


def test_unknown_argument_is_a_usage_error(env):
    assert env["run"]("--bogus").returncode == 2


def _full_run(env):
    r = env["run"]()
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def test_full_run_creates_everything(env):
    _full_run(env)
    home = env["home"]
    fr = home / "bin" / "freerouting"
    assert (home / "Netloom").is_dir()
    assert (fr / "freerouting.jar").read_bytes() == GOOD_JAR
    javas = [p for p in fr.rglob("java") if os.access(p, os.X_OK)]
    assert javas, "no executable java under ~/bin/freerouting"
    wrapper = fr / "freerouting"
    assert wrapper.is_file() and os.access(wrapper, os.X_OK)
    plist = home / "Library" / "LaunchAgents" / "com.netloom.server.plist"
    assert plist.is_file()
    assert (env["repo"] / "web" / "dist" / "index.html").is_file()
    calls = env["calls"]()
    assert any(c.startswith("brew bundle install") for c in calls)
    assert any(c.startswith("launchctl bootstrap") for c in calls)
    assert "open http://127.0.0.1:8765/" in calls
    # leftover temp files would show up here
    assert not [p for p in fr.iterdir() if p.name.startswith(".")]


def test_wrapper_execs_installed_java_with_jar_and_args(env):
    _full_run(env)
    fr = env["home"] / "bin" / "freerouting"
    e = dict(env["base"])
    r = subprocess.run([str(fr / "freerouting"), "-de", "a b.dsn", "-do", "x.ses"],
                       env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    last = env["calls"]()[-1]
    assert last == f"stub-java -jar {fr / 'freerouting.jar'} -de a b.dsn -do x.ses"
    assert "Contents/Home/bin/java" in (fr / "freerouting").read_text()


def test_second_run_skips_finished_steps(env):
    _full_run(env)
    wrapper = env["home"] / "bin" / "freerouting" / "freerouting"
    wrapper_before = (wrapper.read_bytes(), wrapper.stat().st_mtime_ns)
    plist = env["home"] / "Library" / "LaunchAgents" / "com.netloom.server.plist"
    plist_before = plist.read_bytes()
    env["log"].write_text("")
    r = _full_run(env)
    skipped = [ln for ln in r.stdout.splitlines() if "skipped" in ln]
    for word in ("brew bundle", "venv", "jar", "JRE", "wrapper", "web build", "LaunchAgent"):
        assert any(word in ln for ln in skipped), f"{word} not skipped:\n{r.stdout}"
    assert wrapper.read_bytes() == wrapper_before[0]
    assert wrapper.stat().st_mtime_ns == wrapper_before[1]
    assert os.access(wrapper, os.X_OK)
    assert plist.read_bytes() == plist_before
    again = [c for c in env["calls"]() if c.startswith(("brew bundle install", "uv ", "curl ", "npm ", "launchctl boot"))
             and "http://127.0.0.1:" not in c]  # the "is the server up" check is a read
    assert again == []


def test_rerun_after_failed_pip_install_installs_again(env):
    r = env["run"](STUB_UV_PIP_FAIL="1")
    assert r.returncode != 0
    assert (env["home"] / ".venvs" / "netloom" / "bin" / "python").exists()
    env["log"].write_text("")
    r = _full_run(env)
    calls = env["calls"]()
    assert any(c.startswith("uv pip") for c in calls)
    assert not any(c.startswith("uv venv") and c.endswith("/.venvs/netloom") for c in calls)
    assert "venv" not in "".join(ln for ln in r.stdout.splitlines() if "skipped" in ln)


def test_second_run_restores_a_non_executable_wrapper(env):
    _full_run(env)
    wrapper = env["home"] / "bin" / "freerouting" / "freerouting"
    wrapper.chmod(0o644)
    _full_run(env)
    assert os.access(wrapper, os.X_OK)


def test_sha_mismatch_fails_and_leaves_no_jar(env):
    (env["fixtures"] / "bad").write_bytes(b"TAMPERED")
    r = env["run"](STUB_JAR_FIXTURE="bad")
    assert r.returncode != 0
    assert "sha256" in r.stdout + r.stderr
    fr = env["home"] / "bin" / "freerouting"
    assert not (fr / "freerouting.jar").exists()
    assert not [p for p in fr.iterdir() if "jar" in p.name]
    assert not (fr / "freerouting").exists()
