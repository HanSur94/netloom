# Agent memory: the transcript is the conversation (design note)

Status: shipped.

## Problem

`run_agent` built `[system, user]` for every turn, so the in-app agent forgot
the previous message: "add an led" → placed D2, then "und wo?" arrived with no
idea what "where" referred to.

## Design

`agent_core.chat_history(project_dir, channel, current_text)` reads the
channel's transcript (`netloom.read_chat_tail`) and turns it into chat
messages before the new user turn:

- roles: `user` → `user`, `agent` → `assistant`.
- dropped: tool narration (`→ model…`), raw tool JSON (`{…}`), `agent error:`
  lines, empty rows — that is our log, not the conversation.
- the message being answered is removed (it is passed explicitly, once).
- ceiling: the last **12 turns** and **6000 characters**, oldest dropped first.

Design state (chosen and ruled-out parts, decisions, next steps) lives in the
plan file, see `agent-plan.md`; the transcript stays the conversation memory.

## Non-goals

- Summarising long conversations (the char cap is the honest ceiling; the
  transcript is on disk if a longer context ever matters).
- Cross-channel or cross-project memory.
- A vector store: the transcript is already the source of truth.

## Acceptance

`test_the_agent_remembers_the_transcript`: a prior user turn and the agent's
reply appear as `user`/`assistant` messages, tool narration does not, and the
current message appears exactly once.
