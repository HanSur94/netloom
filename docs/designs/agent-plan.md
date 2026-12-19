# Design plan file

The plan is what a design has settled: which blocks it has, which part fills
which role (and which parts were ruled out, with the reason), the decisions
taken and the next steps. It lives in the project, so every agent run starts
from it, whatever model or harness runs the turn.

## Files

    <project>/.netloom/plan.json    the plan
    <project>/.netloom/notes.md     free text, at most 64 KiB

`plan.json` has four lists. Entries may carry extra fields; they are kept.

    {
      "blocks":    ["power", {"name": "mcu", "note": "ESP32-C3"}],
      "parts":     [{"role": "3V3 regulator",
                     "candidates": ["AMS1117-3.3", "AP2112K-3.3"],
                     "chosen": "AP2112K-3.3",
                     "ruled_out": [{"mpn": "AMS1117-3.3", "why": "dropout too high"}]}],
      "decisions": ["2 layers"],
      "next":      ["place the regulator"]
    }

Rules (`agent_plan.validate`): a part needs a `role`; a `ruled_out` entry needs
`mpn` and `why`; `next` is a list of strings. Everything is validated before
anything is written. A stored file that cannot be read is reported, never
silently replaced.

## Tools

* `plan.read` returns the plan (an empty one when no file exists) and the notes.
* `plan.update {patch?, notes?}` applies a JSON merge patch (RFC 7386: objects
  merge, `null` removes a key, a list replaces the stored list whole) and/or
  replaces the notes. It writes at once; it is not a ghost edit.

Both are in `agent_core.tool_schemas()`, so the native loop, DeepAgents, the
Claude Code harness and external MCP clients all have them. A read-only (ask)
turn has neither: it gets the plan through its system prompt.

## System prompt

`agent_core.system_prompt()` ends with a plan paragraph
(`agent_plan.prompt_block`):

* with a plan: a summary of at most `SUMMARY_CAP` (1800) characters. Chosen
  parts and next steps come first, then ruled-out parts, open roles, decisions
  and blocks as far as the cap allows. A shortened summary says so and names
  `plan.read`. The rules follow: use the chosen part of a role instead of
  searching again, never re-propose a ruled-out part, record new choices,
  rejections, decisions and next steps with `plan.update`.
* without a plan: "none yet", and the request to record the plan as it forms.
* with an unreadable plan: the problem, and "do not overwrite it".

The summary depends only on the project, not on the model setting. The short
prompt for small local contexts does not carry it.

## Chat API and card

* `GET /api/v1/chat` carries `plan` and `notes`; an unreadable plan comes as an
  empty one plus `plan_error`, the rest of the state is unaffected.
* `POST /api/v1/chat/plan {plan? | patch?, notes?}` is the user's edit, through
  the same validation. `plan` replaces the stored plan whole (an unreadable
  stored file is kept as `plan.json.broken`); an invalid edit is a 400 with the
  validation message and changes nothing.
* The push signature of the chat includes both files, so an open panel shows
  the agent's `plan.update` without a reload.
* The chat panel pins a card above the transcript: collapsed it shows one line
  ("1 of 2 parts chosen · 3 next steps"), expanded the four lists and the
  notes. *Edit* turns it into a JSON field for the plan and a text field for
  the notes; a rejected save keeps the text and shows the server's message; a
  refresh never overwrites an edit in progress.

## Non-goals

* No form editor per field: the card edits the plan as JSON.
* No history of the plan; the file is the current state.
* No merge of concurrent edits: the last save wins.
* The transcript stays the conversation memory (`agent-memory.md`); the plan
  does not replace it.
