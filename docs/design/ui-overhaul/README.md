# Netloom UI overhaul: the Workbench look

The design source of the web client's look (`web/`), drawn in [Pen](https://pen.dev).

| File | What it is |
|---|---|
| `netloom-ui-overhaul.pen` | The design file: mockups, storyboards for every interaction, the component library and all variables. Open it in the Pen app. |
| `a-workbench-light.png`, `a-workbench.png` | The chosen direction "A, Workbench" in light and dark. |
| `components.png` | The component library: controls, rows, headers, app chrome, focus ring. |

The storyboards (agent chat, schematic, PCB, library, simulation, outputs, project pane, settings,
dialogs) are boards in the Pen file. Export them from there when you need pictures; they are not
checked in because they are large.

## How the design maps to the code

- **Tokens.** The Pen variables are the CSS custom properties at the top of `web/src/styles.css`:
  `bg`, `canvas`, `surface`, `surface2`, `line`, `line-strong`, `t1` to `t3`, `accent`, `focus-ring`,
  `ok`, `warn`, `bad` and the radii. Dark is the default set, `data-theme="light"` on `<html>` switches.
  Change a colour in both places.
- **Type.** IBM Plex Sans and IBM Plex Mono, bundled with the client (`web/src/fonts.css`), so the
  app needs no network. Canvas text keeps its own monospace stack.
- **Layout.** Top bar (project, file, search, session), activity rail (one entry per workspace),
  project pane, canvas with its toolbar, and the dock on the right with the tabs Properties, Parts,
  Agent and History. A folded dock leaves its tabs as a slim rail.
- **Bottom panel.** One panel under the canvas with the tabs Checks (ERC, DRC and the review of the
  workspace in front), Log and Agent activity. Closed it takes no room; the three buttons in the
  status bar open it on a tab and show the counts. Code: `web/src/app/bottomPanel.ts`.
- **Zoom.** A pill in the lower right corner of the canvas: out, the zoom in percent, in, fit.
- **Empty agent thread.** A thread without messages shows what the agent can do with the open file
  as cards (one click sends the request) and the other threads of the project.
- **Contrast.** Text meets 4.5:1 on every surface, field borders (`line-strong`) meet 3:1, and
  every control is at least 24 px high.
- **Wording.** No middle dot between words or values: a comma, a colon or plain words.

## Where storyboards disagreed, and what was decided

Some things were drawn in two ways. The Workbench mockup and what the client does won; the other
drawing carries a note in the Pen file (netloom issue 422).

- **History** is a tab of the dock on the right. "Project pane states" 13 to 15 draw it in the left
  pane; their content (graph, search, filters, a commit's files) is what the dock tab shows.
- **Zoom** is the pill on the canvas, not a control in the status bar ("Remaining interactions" 6).
- **The project pane** has the tabs Project, Design and Files with grouped files. The flat list of
  "Start, project and navigation" 3 is not built. Files stays: it lists every file of the folder.
- **Restore a draft** exists for simulation decks, symbols and footprints. Schematic and board edits
  are saved with every command, so they have no drafts ("Start, project and navigation" 2).
- **A closed bottom panel** is opened with the Checks, Log and Activity buttons in the status bar.
- **The dock** keeps its Parts tab next to Properties, Agent and History.

## Drawn but not built yet

Nothing is open at the moment.
