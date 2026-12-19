# ProtoFlow parity, and better: clean-room spec and gap list

Goal: Netloom does everything ProtoFlow (protoflow.ai, a closed-source AI PCB
desktop app) does for its users, and each of those things better. This spec
says, in our own words, what ProtoFlow offers from the user's side, where
Netloom stands today, and what "better" means for each feature. It is the
"what", not the "how", and the input for deciding what Netloom builds next.

Status: ✓ done, ◐ partial, ✗ missing. Effort: S (up to a day), M (days),
L (a week or more), followed by the row's GitHub issue. The tracking issue
is HanSur94/netloom#60. The 56 gap issues of the first version (#4 to #59)
are all closed; every open gap of this version has an issue (#468 to #512).
Rows marked **new** are features ProtoFlow added since version 1.

Version 2, 2026-12-11. Statuses were checked against the code on master at
`176eca2` (row by row in the code, not from the README). ProtoFlow's side was
re-read from its public pages the same day; since version 1 (2026-11-22) its
site added simulation estimates (heat, voltage drop, EMC), an enclosure,
firmware, live JLCPCB ordering, more export formats, sub-agents and phone
remote control. Those are new rows below.

## Clean-room rules

This spec is the only thing that crosses from "study ProtoFlow" to "build
Netloom". Keep it that way.

- **Sources: public material only.** ProtoFlow's public docs
  (github.com/rishik4/protoflow, `docs/`, README, AGENTS.md), protoflow.ai
  (public pages), the Product Hunt listing and partner announcements.
  Nothing else.
- **No reverse engineering of the app.** ProtoFlow's terms (section 6,
  version of 2026-07-08) forbid reverse engineering, decompiling or
  disassembling the software, and bypassing plan limits. So no REA, no ASAR
  unpacking, no network capture, no reading the installed app's files. This
  holds even "for the spec".
- **Behaviour, not expression.** Describe what a feature does for the user.
  Don't copy their wording, UI labels, icons, layouts, colour themes, model
  tier names, prompts or docs text. Where the spec names a ProtoFlow UI label,
  it is only to identify the feature; Netloom picks its own names.
- **Open standards are fair game.** KiCad file formats, SPICE syntax, Gerber,
  IPC/JEDEC package rules, CISPR limits and LCSC part numbers belong to
  nobody here.

## What ProtoFlow is, in one paragraph

A desktop EDA app (macOS, Windows, Linux; version 3.6.9 at the time of
reading) whose native files are KiCad `.kicad_sch` / `.kicad_pcb`. It has a
full manual editor (schematic, symbol, footprint, PCB, 3D, SPICE, BOM, fab
outputs) and an AI agent that goes from a one-line description through plan,
parts, schematic, placement, routing and checks, and in its demos on to an
enclosure and firmware. It adds estimates for part temperatures, rail voltage
drop and EMC, orders boards from JLCPCB in one click, and offers real-time
multi-user editing. AI use is metered in credits across Free, Pro, Max, Ultra
and Enterprise tiers; Max can run builds on the user's own Claude Code or
Codex. Netloom's equivalent shape is the browser workbench, the in-app agent
and the `netloom` MCP server and CLI.

## How Netloom wins

"Better" in the tables below always means one of these:

1. **Your files, your model, your machine.** Plain KiCad files in a folder you
   own, no account, no credits. Any model: your Claude or Codex subscription,
   an API key, or a local model, on every setup and not only on a top tier.
2. **Checks, not claims.** Whatever the agent says is done is backed by a
   deterministic check (ERC, DRC, ratsnest, stock, a stage's exit test). Every
   estimate shows its inputs, its method and its limits, so a result can be
   checked by hand.
3. **An accountable agent.** Every edit is attributed and can be undone;
   rewind, scope guard, stage gates and the plan file keep the user in charge.
4. **Open and scriptable.** Every feature is reachable from the CLI (`--json`,
   exit codes) and the MCP server, so other agents and CI can use it.
5. **Reproducible claims.** Where ProtoFlow publishes vendor-run numbers,
   Netloom publishes a benchmark in the repo that anyone can run again.
6. **What they don't have.** Firmware co-simulation on a simulated MCU,
   several boards joined by cables in one 3D assembly, HDL tools.

## 1. AI assistant (the core)

### 1.1 Modes and harnesses

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Edit mode | Agent changes the open schematic or board | `agent_core.run_agent`, Edit button | ✓ | Already better: three apply modes, scope guard, every edit attributed and undoable | |
| Ask mode | Agent answers, no changes | Design files never touched; the ask tools still write derived files into the project (`renders/`, `netlists/`, `bom/`) | ◐ | Ask writes nothing to the project at all: derived files go to scratch | S, #469 |
| Plan mode | Plan before building | Read-only turn whose steps go to the plan card | ✓ | A plan can be started as a board run with its steps as stages | S, #470 |
| Whole-board build | One prompt to a checked board, "until the checks pass" | `board_run.py`: seven stages with deterministic exit tests and approve / revise / abort gates. **No UI entry**: the mode picker offers Edit, Ask, Plan only, so a run can only be started through the API | ◐ | Put it back in the UI; gates and exit tests are already stricter than "until the checks pass" | S, #468 |
| Run on the user's Claude Code | Max tier only | `agent_claude.py`, tools passed inline, nothing written to config | ✓ | On every setup, not a paid tier | |
| Run on the user's Codex | Max tier only | `agent_codex.py`; always stages edits, no model choice, no usage-limit handoff | ◐ | Same apply modes, model choice and handoff as Claude | M, #471 |
| Local models | Not offered | Ollama and LM Studio presets, model discovery | ✓ | Already better | |
| Sub-agents (**new**) | Early access on top tiers | ✗ (`agent_deep.py` exists, no delegation) | ✗ | Board run hands independent work (part research per block, per-sheet schematic) to parallel workers, each in its own thread and scope, merged through the plan file | L, #473 |

### 1.2 Conversation

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Mention a part or net | `@` picks a ref or net | `mentions.ts` | ✓ | | |
| Attachments | Images and PDFs | png, jpg, pdf up to 10 MB; PDFs searched page by page | ◐ | OCR for scanned datasheets, so they can be searched too | M, #474 |
| Voice input | On-device speech to text | Browser speech API, where the browser has it | ✓ | | |
| Model and effort | Per conversation | Per thread (Codex: fixed) | ✓ | | |
| Permission mode | Direct or approve each change | review / small / all | ✓ | | |
| Questions with a recommended option | ✓ | `agent.ask`, auto mode takes the recommendation | ✓ | | |
| Live step log | ✓ | Tool rows as they run | ✓ | | |
| Stop, queue, steer | ✓ | ✓ | ✓ | | |
| Rewind to a message | ✓ with versions | ✓ with versions | ✓ | | |
| Parallel chats | ✓ | Up to three turns per project | ✓ | | |
| Saved conversations | ✓ | Per project, archive, rename, summarize | ✓ | | |
| Diagrams in chat | ✓ | Mermaid in chat, opens as a tab | ✓ | | |
| Usage meter | Credits left | Tokens and cost per turn and thread | ◐ | Also show the subscription quota (5-hour and weekly) for Claude and Codex | S, #475 |
| New-project card | ✓ | ✓ | ✓ | | |
| Skills and slash commands | Not stated | Built-in, user and project skills; `/compact` | ✓ | Already better | |
| Web search | Not stated | Built in, no search key needed | ✓ | | |

### 1.3 What the agent can do

| Capability | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Schematic from a prompt, with sections | ✓ | ✓ | ✓ | | |
| Targeted schematic edits | ✓ | no-connect, rename net, delete and rejoin, insert series, swap symbol | ✓ | | |
| Scope guard | ✓ | Out-of-scope edits always staged and flagged | ✓ | | |
| Placement and outline tools | Regions, edges, rows, rings, sides; outline presets | ✓ (polygon instead of a star preset) | ✓ | | |
| Board setup by the agent | Stackup, net classes, diff pairs | Layer count 2/4/6 with a default stackup, net classes with diff-pair width and gap; no per-layer stackup by the agent, no pair assignment, no pair-aware routing | ◐ | Diff pairs assigned and routed as pairs, length matched, checked by DRC | M, #476 |
| "Done" means ratsnest empty and DRC clean | ✓ | Hard gate in a board run; in single turns a status report plus a prompt rule | ◐ | Hard gate in every board-editing turn: the turn cannot end as done with open nets or DRC errors | S, #477 |
| Stock-aware part choice | ✓ | Filters, basic and in-stock first, alternatives in the plan | ✓ | | |
| Datasheet lookup and reading | ✓ | ✓ | ✓ | | |
| Part from a datasheet | ✓ | ✓ | ✓ | | |
| Locked parts ask first | ✓ | ✓ | ✓ | | |
| Schematic review with findings | ✓ | Rule checks plus one model question per IC; Fix / Discuss / Dismiss | ✓ | Each model finding cites the datasheet page it comes from | S, #479 |
| SPICE from chat, waveform in chat | ✓ | ✓ | ✓ | | |
| Firmware generation (**new**) | Demo: C++ with pins from the schematic | ✗: the agent can run an ELF in LabWired but cannot write firmware | ✗ | Generated firmware is compiled and run in LabWired against the schematic's circuit before you flash it, so the pin map and the behaviour are checked | L, #478 |

### 1.4 Plan and memory

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Live design plan | ✓ | `.netloom/plan.json`, pinned card, in every system prompt | ✓ | | |
| Handoff before a usage limit | ✓ | Claude harness only | ◐ | Same for Codex and the key providers | M, #472 |
| No pollution of the project | ✓ | No AGENTS.md / CLAUDE.md; own state under `.netloom/` | ✓ | | |

## 2. Schematic editor

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Lasso select | ✓ | Alt-drag, schematic and PCB | ✓ | | |
| Auto-connect | ✓ | ✓ | ✓ | | |
| Cleanup with review list | ✓ | ✓, plus collinear wire merge | ✓ | | |
| Sections | ✓ | ✓, plain KiCad rectangles so KiCad shows them | ✓ | | |
| Command palette | Run any command by name | Grouped menu with shortcuts; no type-to-filter, no hotkey | ◐ | Type-to-filter palette on ⌘K that also searches parts and nets | S, #480 |
| Components and nets panels | Nets grouped power / ground / signal | Flat net list | ◐ | Group nets, and show each net's class and DRC state | S, #481 |
| Quick-place keys | ✓ | ✓, user-assignable | ✓ | | |
| Symbol editor | ✓ | ✓ | ✓ | | |

## 3. Parts

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Catalogue search | LCSC, JLCPCB, DigiKey, Mouser in one place | LCSC/JLCPCB, DigiKey, KiCad libraries; stock, package, maker filters; no category filter, no 3D preview, no footprint preview for KiCad results | ◐ | Category filter and 3D preview in the result | M, #482 |
| Mouser (**new**) | ✓ | ✗ | ✗ | One row per part with price and stock across LCSC, DigiKey and Mouser | M, #483 |
| Import part packages | ✓ | `.zip`, `.kicad_sym`, `.kicad_mod`, `.lib`, `.mod`, 3D, with review | ✓ | | |
| Part generator | Name, datasheet, pinout image; export to other EDA formats | ✓, saves KiCad only | ◐ | Low priority: export to other formats only if users ask | M, #484 |
| Footprint editor | Pads, package generator, pad arrays, checks | Generator covers chip, SOIC, BGA only | ◐ | Generator for QFN, QFP, SOT, TSSOP, DIP from the JEDEC tables `part_packages.py` already has | M, #485 |
| Datasheet viewer | ✓ | Search, outline, zoom | ✓ | | |

## 4. PCB

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Sync review grouped by change | ✓ | ✓ | ✓ | | |
| Outline presets and DXF | ✓ | ✓ with preview and hole candidates | ✓ | | |
| Autoplace options | ✓ | ✓ | ✓ | | |
| Placement by function and signal flow (**new**) | "Parts placed by function and signal flow" | Autoplace by connectivity; grouping by function only when the agent places a group by hand | ◐ | Schematic sections become placement regions automatically, ordered by signal flow (connector, protection, regulator, MCU, outputs) | M, #486 |
| Autorouter panel | Presets, layer filters, completion summary | Presets, layers, live log, stop with keep / discard | ✓ | Reproducible routing benchmark in the repo (see section 9) | |
| Mounting holes | ✓ | Four corners in one step | ◐ | Single holes too | S, #487 |
| Measure and origin | ✓ | ✓ | ✓ | | |
| Board setup and stackups | ✓, stackups set up for you | Rules, net classes, stackups for 2/4/6 layers; no board-size presets | ◐ | Size presets | S, #488 |
| Layer count (**new**) | Examples up to 8 layers | Up to 6 | ◐ | 8 layers | M, #489 |
| Fab-rule DRC presets | DRC against fab rules | JLCPCB 2/4/6 layers, PCBWay 2 layers | ✓ | | |
| Pours, planes, stitching | ✓ | Zones and ground planes; no via stitching | ◐ | Via stitching along plane edges and around RF nets, as one undoable step | S, #490 |
| 3D model offset and rotation | ✓ | ✓ with auto-align | ✓ | | |

## 5. Simulation and analysis

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| SPICE on the schematic | OP, transient, AC, DC sweep, waveforms | Same, plus probes, ideal supplies from rail names, short rail summary | ✓ | | |
| Parts without a model | ✓ | Stand-in and exclude work; "model from datasheet" is listed but not available | ◐ | Model from the datasheet, checked against the datasheet's own curves before it is used | M, #491 |
| Built-in models | ✓ | 13 models | ◐ | Broader set: common MOSFETs, LDOs, op-amps, Schottkys, TVS | S, #492 |
| Part temperatures (**new**) | Estimated from datasheet power, hot spot marked on the board | ✗ | ✗ | Power per part from the SPICE operating point (not only the datasheet), θJA from the datasheet and the copper under the part; every number shows its inputs; markers like DRC | L, #493 |
| Rail voltage drop (**new**) | Drop to every load, mapped on the copper | ✗ | ✗ | Resistive mesh of the real tracks and zones with the loads' currents from SPICE; worst load and the narrowest copper called out, with a fix the agent can apply | L, #494 |
| EMC and return paths (**new**) | Return-path errors, emissions against CISPR 32 Class B | ✗ | ✗ | Deterministic return-path rules first (fast net over a plane split, layer change without a nearby return via, no reference plane), as DRC-style markers; emission estimates only with their method and limits shown | L, #495 |
| Firmware co-simulation | Not offered | LabWired MCU plus analog solver | ✓ | Already better | |

## 6. 3D and mechanical

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| 3D view | ✓ | Board with models, missing models marked with the reason | ✓ | | |
| STEP export | ✓ | STEP and VRML | ✓ | | |
| Enclosure (**new**) | Case around the board, openings, screws, STEP and STL, assembly guide | ✗ | ✗ | Parametric enclosure built from the assembly (several boards and cables), openings at connectors, every dimension editable by the user or the agent, STEP and STL | L, #496 |
| Several boards with cables | Not offered | `assembly.py`, cables, cross-board checks | ✓ | Already better | |

## 7. Outputs and ordering

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Gerber, drill, ZIP | ✓ | ✓ with per-part readiness audit | ✓ | | |
| BOM and positions | JLCPCB format | JLCPCB format; PCBWay and NextPCB shown as "not yet" | ◐ | PCBWay and NextPCB formats | M, #497 |
| Gerber viewer (**new**) | ✓ | ✗ | ✗ | Viewer that overlays the Gerbers on the board so differences show | M, #498 |
| DXF export | ✓ | ✗ (import only) | ✗ | Outline and layers as DXF for laser and CNC | S, #499 |
| Export preflight (**new**) | Blocks unsupported geometry, flags empty zones | DRC and unrouted check before export | ◐ | Also flag empty or unfilled zones and geometry the fab cannot make | S, #500 |
| Ordering | One click to JLCPCB with its audit coming back into the editor | Hand-off: reveals the ZIP and opens the quote page | ◐ | Upload through a fab's API once one is documented, with the quote shown in the editor; until then the hand-off | L, #501 |
| BOM view | Prices, distributors | LCSC prices, manual prices, alternatives from the agent, CSV | ◐ | Distributor comparison (with Mouser, section 3) | M, #483 |
| Export to other EDA tools (**new**) | Altium, EAGLE, PADS, EDIF | Netlists only (PADS, Cadstar, OrCAD, Allegro) | ✗ | Low priority: KiCad files open in most tools | L, #502 |

## 8. Files, history, collaboration

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| KiCad native files | ✓ | ✓; legacy `.lib` / `.mod` converted, KiCad 5 projects not upgraded | ◐ | Upgrade KiCad 5 projects on open | S, #503 |
| Import Altium, EAGLE, EasyEDA | ✓ (also EDIF) | Through KiCad's importers; boards work, schematics only where KiCad has an importer | ◐ | | |
| Schematic PDF to a real schematic | Not stated | Agent tool, no UI entry | ✓ | Already better; add a UI entry | S, #504 |
| Comments in the file | ✓ | Stored in the `.kicad_sch`, agent replies | ✓ | | |
| Autosave and recovery | ✓ | ✓ | ✓ | | |
| Version history, user vs AI | ✓ | ✓ | ✓ | | |
| Git | Branches, diff overlay, GitHub | Init, clone, stage, commit, branches, merge, diff on the canvas; no push, pull, fetch | ◐ | Push, pull and fetch, with the canvas diff on incoming changes before a merge | M, #505 |
| Live collaboration | Real time over the internet, live cursors | LAN only, PIN / link / QR, roles, follow, cursors; no TLS | ◐ | Over the internet with TLS, end to end without a hosted account (for example through the user's own tailnet) | L, #506 |
| Docking and themes | Custom themes | Auto / light / dark | ◐ | Low priority | S, #507 |
| Reference designs to fork | ✓ | BoardRepo: preview and clone from a pasted link | ◐ | Browsable catalogue inside the app | M, #508 |

## 9. Platform and reach

| Feature | ProtoFlow | Netloom today | St | Better | Effort |
|---|---|---|---|---|---|
| Desktop app | Mac, Windows, Linux | Browser on localhost, or the container | ◐ | One-command install, and an installable app; the browser stays the main surface | L, #509 |
| Phone (**new**) | Remote control of a build | Full UI over Tailscale; nothing phone-specific | ◐ | Phone view for a running board run: progress, gates (approve / revise / abort) and questions | M, #510 |
| CLI and MCP | Mentioned | Full CLI with `--json` and exit codes, MCP server | ✓ | Already better | |
| Benchmark (**new**) | Vendor-run routing benchmark | None | ✗ | A benchmark set of boards in the repo with a script that routes and checks each one with KiCad's DRC; results kept per release | M, #511 |
| Engineering calculators (**new**) | Many web calculators | ✗ | ✗ | A few that the agent and DRC use too (IPC-2152 trace width, impedance, via current) instead of a long list | M, #512 |

## 10. What we don't copy

- Hosted credits, model tiers and their names, pricing.
- Account sign-in, guest mode, SSO and the rest of their enterprise package.
- "Help improve the AI" data collection on by default. If Netloom ever
  collects anything, it is off by default.
- Marketing-site extras: the online design checker, the course, the long
  calculator list.
- Their look: icons, colour themes, panel layout, wording.

## 11. Build order

Fix what makes the agent trustworthy first, then close the gaps ProtoFlow
leads with, then the upgrades. Cheapest first within a step.

1. **Board run back in the UI** (#468, S). The strongest feature cannot be
   started.
2. **Trust basics** (S each): "done" as a hard gate in every board turn
   (#477), Ask with no writes (#469), export preflight for empty zones and
   unmakeable geometry (#500).
3. **Output gaps** (S to M): DXF export (#499), Gerber viewer (#498),
   PCBWay and NextPCB BOM formats (#497).
4. **Analysis** (L each), the area ProtoFlow now leads with: rail voltage
   drop first (#494; the copper geometry and SPICE currents exist), then
   part temperatures (#493), then return-path rules (#495).
5. **Firmware generation checked in LabWired** (#478, L). Turns our co-simulation
   into the advantage.
6. **Parts breadth** (M): Mouser and distributor comparison (#483),
   category filter (#482), more package generators (#485).
7. **Board breadth** (S to M): placement by sections and signal flow
   (#486), via stitching (#490), 8 layers (#489), diff-pair routing (#476).
8. **Benchmark in the repo** (#511, M).
9. **Enclosure from the assembly** (#496, L).
10. **Reach** (M to L): git push and pull (#505), collaboration over the
    internet (#506), phone view for board runs (#510), Codex at parity with
    Claude (#471, #472).
11. **Sub-agents in the board run** (#473, L).
12. Low priority: export to other EDA formats (#484, #502), calculators
    (#512), desktop packaging (#509), custom themes (#507), fab upload API
    (#501).

The small items not named above (#470, #474, #475, #479 to #481, #487,
#488, #491, #492, #503, #504, #508) can be picked up at any time.

## Sources

Public only.

Read 2026-12-11:

- protoflow.ai: home, /pricing, /features/routing, /features/simulation,
  /manufacturing, /works-with, /docs (index), /download
- producthunt.com/products/protoflow-2
- pcbway.com/blog/News/PCBWay_Plug_In_for_ProtoFlow_2ee42587.html

Read 2026-11-22 (version 1):

- github.com/rishik4/protoflow: README.md, AGENTS.md, llms.txt, docs/*.md (27
  pages)
- protoflow.ai: home, /pricing, /docs, /docs/settings, /compare/kicad-mcp,
  /terms (last updated 2026-07-08)
- producthunt.com/products/protoflow-2

ProtoFlow's performance figures (hours saved, the routing benchmark) are the
vendor's own and were not checked.
