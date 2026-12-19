# Rewind, versions and parallel turns

How an agent turn is tied to the edits it makes, and what is built on that.

## The turn of an edit

`edit_session.turn_context(thread, turn_id)` marks the current thread of
execution as working for one chat turn: `thread` is the chat channel, `turn_id`
the id of the user message. It is set

* by the turn worker (`netloom.start_agent_turn`) and around every tool call of
  the native loop and the DeepAgents harness,
* in the MCP server of a Claude Code turn, from `NETLOOM_TURN=<thread>:<id>`
  (the harness puts it into the server's environment) and `--thread`,
* when a ghost is applied: with the turn that proposed it, not the click.

Edits from the browser or the HTTP API run on other threads and carry nothing.

## Ledger entries

Inside a turn `EditModel.record` adds to the entry in
`.netloom-workflow/edit-undo.jsonl`: `thread`, `turn_id`, `path` (project
relative) and `pre` / `post`, the SHA-256 of the file text before and after
the edit. The texts are kept in `.netloom-workflow/turn-blobs/<sha>` (96 MB,
oldest dropped first). Entries without these fields read as before.

`edit_session.rewind(project, thread, turn_ids, interleaved=None)` undoes the
still-applied entries of those turns, newest first, in all files, all or
nothing. Where nothing else stays applied on top in a file, the file gets its
`pre` text back exactly; otherwise the inverse ops run. Other applied edits
after the oldest entry raise `InterleavedError` unless `interleaved` is `keep`
or `include`; a refill barrier raises `BarrierError`. Rewound entries get
`rewound: true`: the plain redo skips them and a later edit does not drop
them. `edit_session.reapply` applies their forward edits again.

## Transcript versions

`chat_versions.py` keeps `.netloom/chat-versions/<channel>.json` beside the
append-only transcript: the superseded message ids, the version groups, and
for each rewound message the turns that followed it (its branch).
`POST /api/v1/chat/rewind`, `chat/send` with `resend_of`, and
`POST /api/v1/chat/switch-version` drive it. `GET /api/v1/chat` marks rows of
rewound turns `status: superseded`; the agent's history leaves them out.

## Parallel turns and stale ghosts

`agent_turns.py` runs at most three turns per project and one per thread; the
rest wait in order (`turns` in `GET /api/v1/chat`). A ghost stores `channel`,
`msg` and `base` (hash of its file when it was built). Apply on a changed file
previews the edit again under the project lock: it must still validate and
every item it changes or removes must be in the state it was built on,
otherwise the ghost stays as `status: stale` (Dismiss or Re-run).
