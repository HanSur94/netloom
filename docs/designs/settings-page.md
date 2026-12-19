# Settings page: agent backend, model and API key (design)

Status: review-resolved (goldfish-settings-page/readiness.md).

## 1. The Problem

The in-app agent's credentials only exist as environment variables of the
viewer process (`agent_core.llm_config()`: OPENROUTER_API_KEY, else
OPENAI_API_KEY + base URL). Anyone who does not start the server from a
shell with those vars gets `503 in-app agent needs OPENROUTER_API_KEY`, and
the chat silently falls back to Hermes mode. There is no place in the UI to
say "use this model" or "use my key", and the backend choice lives in
localStorage (per browser) while the agent runs server-side.

## 2. Options

- **A. Keep env only** (status quo): correct for CI/headless, useless in the
  browser, and the run-viewer.sh wrapper still needs a file he cannot edit
  from the app.
- **B. localStorage only**: the key would live in the browser and be sent on
  every request — the agent runs in the server process, so the key must be
  reachable there anyway. Rejected.
- **C. Server-side settings file + a settings dialog** (chosen): one JSON in
  `~/.netloom/settings.json` (0600), read by `llm_config()`, edited through
  `GET/POST /api/v1/settings`. Env stays as a fallback and is reported as the
  source when used.

## 3. Design

### Storage

`~/.netloom/settings.json`, mode 0600, shape:

```json
{"agent": {"backend": "agent", "model": "deepseek-chat",
           "base_url": "https://api.deepseek.com/v1", "key": "sk-…"}}
```

- `backend`: `agent` (in-app agent) or `hermes` (inbox → kanban).
- `model`, `base_url`, `key` used only by the `agent` backend.
- Resolution order for the LLM: **settings file first**, then
  `OPENROUTER_API_KEY`, then `OPENAI_API_KEY`+`OPENAI_BASE_URL`. The
  response reports which source won.

### Validation rules (pinned)

POST accepts only these keys, everything else is ignored:

| field | rule |
|---|---|
| `agent.backend` | `"agent"` or `"hermes"` |
| `agent.model` | 0..64 chars, `[A-Za-z0-9._:/-]` |
| `agent.base_url` | 0 or an `http(s)://host[:port]/path` URL, ≤ 200 chars; **required** when a key is set |
| `agent.key` | 0..200 printable chars; `""` clears, absent keeps |

A key set with an empty base_url is rejected (422) — the agent never guesses
a provider. Model stays a free text field with two suggestions
(`deepseek-chat`, `deepseek-reasoner`); no static per-provider list.

### CSRF guard (pinned)

`POST /api/v1/settings` and `POST /api/v1/settings/test` require
`Content-Type: application/json` **and** an `Origin` that is absent or
resolves to `127.0.0.1`/`localhost`/`::1`. Rationale: a JSON body type
forces a CORS preflight for any other origin (which this server never
answers), and the Origin check stops the `text/plain` fallback. The same
guard is applied to `/api/v1/pcb/refill` (it also rewrites files).

### API (`view_api_v1.py`)

Routes live **above** the "no project" gate: settings are install-wide.

- `GET /api/v1/settings` → `{backend, model, base_url, key_set, key_hint,
  source, models: [...]}`; the key itself is NEVER returned (`key_hint` =
  last 4 chars). `models` is a short static list per base URL (deepseek:
  `deepseek-chat`, `deepseek-reasoner`; otherwise `auto`), so the form can
  offer suggestions without a network call.
- `POST /api/v1/settings` → validated merge per the table above, one
  read-modify-write under a module lock (concurrent saves cannot lose a
  change). Writes atomically at 0600 (`os.open(..., 0o600)` + `os.replace`).
  A corrupt file is moved to `settings.json.corrupt` and treated as unset.
  `NETLOOM_SETTINGS_PATH` overrides the location so tests never touch the real
  file.
- `POST /api/v1/settings/test` → one 8-token chat call with the resolved
  config, `{ok, model, ms, error}`; never echoes the key.

### Agent

`agent_core.llm_config()` gains the settings-file lookup (same
`(base, key, model)` tuple), so every caller — chat agent, tools, the test
endpoint — picks it up with no further plumbing.

### UI

- Header `⚙` button opens a `SettingsDialog` (same overlay pattern as
  `BoardSyncDialog`). Focus: first field autofocused, `Tab` wraps inside the
  dialog, `Esc` closes; the shell's global key handler gains a
  `settings.isOpen` guard so editor shortcuts stay out. A `Remove key`
  button posts `key: ""`.
- Section **Agent**: backend radio (`In-app agent` / `Hermes`), model field
  with a datalist of `models`, base URL field, API key field
  (`type=password`, placeholder "saved ····1234" when a key exists), a
  **Test** button showing `ok · 320 ms · deepseek-chat` or the error, and
  **Save**.
- One source of truth: the chat mode comes from `GET /settings.backend`.
  `localStorage` keeps only the *session* override when the user clicks the
  other mode button; the default and the availability message both derive
  from the server state. After Save the shell calls `chat.refresh()` so the
  buttons and the mode follow immediately.
- Sections are plain `<fieldset>`s: adding the next settings group later is
  one fieldset + one API field, no new component.

## 4. Non-goals

- Per-project settings (the agent's key is per install, not per project).
- OS keychain storage — `0600` JSON is the honest ceiling; a `ponytail:`
  comment names the upgrade path (keyring).
- A generic settings framework, theming, or viewer prefs beyond the agent.
- Multi-user auth: the viewer binds 127.0.0.1, same trust model as the file.

## 5. Risks

- A key in a JSON file is readable by anything running as the user. Same as
  the env var it replaces; the file is 0600 and never logged.
- `GET /settings` reveals the last 4 characters of a key (standard hint
  practice, no more).
- A wrong base URL produces a clear error on Test; the agent reports it in
  chat as a normal `AgentError`.
- Settings file precedence over env could surprise a script-driven run: the
  response names the winning source, and the env path stays documented.

## 6. Acceptance

- Fresh install, no env key (`run-viewer.sh` warns instead of exiting):
  ⚙ → paste DeepSeek key + base URL, model `deepseek-chat` → Save → Test
  returns `ok`; chat in `agent` mode answers and can call tools.
- A `text/plain` POST or a foreign `Origin` is rejected 403; the key never
  appears in any response body.
- The same key never appears in any HTTP response (test greps the body) or
  in `GET /settings` (only `key_hint`).
- `POST /settings` with `key: ""` clears it; `GET` then shows
  `key_set: false` and the chat falls back to Hermes with a clear reason.
- Settings survive a viewer restart (file), and the file is mode 0600.
- Esc closes the dialog; the editor keeps working (no modal left behind).
