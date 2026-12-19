# Contributing to Netloom

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Reporting a bug

Open an [issue](https://github.com/HanSur94/netloom/issues/new/choose) with what you did, what you
expected, and what happened. `netloom version`, your OS, and the KiCad version help a lot. If a
specific design triggers it, attach a minimal `.kicad_sch` / `.kicad_pcb` that shows the problem.

## Development setup

You need what the installer installs: KiCad 10, ngspice, Python 3.12, Node 22.

```bash
git clone https://github.com/HanSur94/netloom.git
cd netloom
python3 -m venv .venv && .venv/bin/pip install -r requirements-test.txt
npm --prefix web ci && npm --prefix web run build
.venv/bin/python scripts/netloom/netloom.py ~/Netloom 8797   # then open http://127.0.0.1:8797/
```

`npm --prefix web run dev` serves the web client with hot reload; the
[manual](docs/reference/manual.md) describes the server, the tools and the file layout.

## Tests

The CI runs two jobs on every pull request. Run the same commands before you open one:

```bash
# python, from the repository root (the CI job also shellchecks and dry-runs the installer)
.venv/bin/pytest -q -n auto

# web (the build runs the typecheck first)
cd web && npm test && npm run build
```

Master is checked once a night rather than on every merge.

The CI runner has no KiCad, ngspice or KiCad python; tests that need them are skipped with a
reason (`pytest -q -rs` lists them). With the tools installed, the same tests run locally.

## Pull requests

- Keep a pull request to one change, with a test that fails without it.
- Follow the style of the code around you; the user-facing text is plain and specific.
- Add a line under *Unreleased* in [CHANGELOG.md](CHANGELOG.md) for anything a user would notice.

By contributing you agree that your contribution is licensed under the [MIT license](LICENSE).
