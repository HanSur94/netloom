# Routing benchmark

`scripts/netloom/bench_route.py` measures the autorouter on a fixed list of boards
(`bench/route/boards.json`). Each board is copied into a temp folder, stripped of its tracks
and vias, routed with `kicad_autoroute.py` and checked with `kicad_drc.py` on the routed file.
Nothing under `samples/` is written.

## Run it

```
python3 scripts/netloom/bench_route.py                 # all boards, writes bench/route/results/<version>.json
python3 scripts/netloom/bench_route.py --only rc_led   # one board
python3 scripts/netloom/bench_route.py --preset NAME   # a kicad_autoroute.py preset
python3 scripts/netloom/bench_route.py --out FILE.json # write the results elsewhere
```

It needs KiCad 10 (its Python and `kicad-cli`) and the Freerouting CLI; without them it exits 4
and names what to install. The last line is `routed N/M, DRC-clean K/M`.

`<version>` is the output of `git describe --tags --always --dirty`.

## Compare releases

```
python3 scripts/netloom/bench_route.py --table
```

reads every JSON file in `bench/route/results/`, runs no board and prints the table below
(sorted by version, then board). Paste its output here before a release.

## Metrics

| Metric | Meaning |
|---|---|
| `routed` | The router left no connection open (`after.unconnected == 0` in the route report). |
| `drc_errors` | Number of DRC errors on the routed board. Warnings are not counted. |
| `drc_clean` | `routed` and `drc_errors == 0`. |
| `tracks` | Track segments on the routed board. |
| `vias` | Vias on the routed board. |
| `seconds` | Wall-clock time of the whole board (copy, strip, route, DRC). |

The metrics follow the ideas of the [PCBWorld](https://github.com/PCBWorld) metrics page
(BSD-3-Clause), whose routed / DRC-clean split we adopt.

## Results

| version | board | routed | drc_errors | drc_clean | tracks | vias | seconds |
|---|---|---|---|---|---|---|---|
