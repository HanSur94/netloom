# BoardRepo: how boards are downloaded

Netloom turns a BoardRepo link (`boardrepo.com/<owner>/<board>`) into a checked
KiCad source folder in a local cache, `~/.netloom/boardrepo/<owner>/<board>/<version>/`.
This page records the research on how the files can be fetched, and the decision.

## Decision

**The route is the BoardRepo MCP server** (`https://boardrepo.com/mcp`), called from
the server side by a small MCP client. There is no public, documented download
endpoint (no archive/zip, no file listing) that automated clients are allowed to use.
T2 builds the MCP client and the read-only agent tool on top of the checked cache
writer in `scripts/netloom/boardrepo.py`. The server needs an OAuth bearer token
(scope `read:public`): set it in the environment variable `NETLOOM_BOARDREPO_TOKEN`.
Without it the agent tool `boardrepo.open` is not offered; a 401/403 answer is
reported as code `unauthorized`.
The preview and clone of the BoardRepo dialog (`create_preview`, `clone`) take the same
links and get the files the same way, through `open_link` and its cache: there is no
`/boards/<name>` page and no `/api/boards` route to fetch from (both 404, see below).
Only KiCad files are fetched (`.kicad_*`, `sym-lib-table`, `fp-lib-table`).

## MCP tool names

The client calls `get_board`, `read_file` and the file listing. The directory listing of
the server (Claude connector directory, seen 2026-12-08, server version 0.4.1) names seven
tools: `get_board`, `get_bom`, `list_board_files`, `list_my_boards`, `read_file`,
`read_schematic`, `search_boards`. So the listing is `list_board_files`, not `list_files`
as first assumed. The live `tools/list` and the argument names were not checked: that
needs a token (an unauthenticated `initialize` answers 401, 2026-12-11). The client
therefore accepts either name for the listing, whichever `tools/list` offers.

## search_boards

`boardrepo.search(query)` finds boards by name through the MCP tool `search_boards`
(`boardrepo_mcp.Client.search`), called with the single argument `{"query": <text>}`.
**The answer schema is unverified**: it needs a token and the owner's live check is still
pending. The client takes a bare list or an object with the list under `hits`, `boards` or
`results`, each hit with `owner`, `board`, `title`, `description`, `version`.
`tests/fixtures/boardrepo/search_boards.json` is hand-written, not a recorded answer. A server whose
`tools/list` lacks `search_boards` still works for opening links; only the search fails
with `unsupported`.

The query is trimmed, then must have 2 to 100 characters. The result is
`{ok, code, message, hits}`; at most 25 hits, in server order. Each hit has `owner`, `board`,
`title`, `description` and `version`, length-capped and marked as untrusted data, plus an
unmarked `link` (`boardrepo.com/<owner>/<board>[@<version>]`) built from the raw values, which
can be given to `open_link`. A hit without a valid owner or board (or with an invalid
non-empty version) is dropped; a missing title, description or version is kept.

Error codes: `bad_query` (not text, or too short or long), `web_disabled`, `unauthorized`
(HTTP 401/403), `unsupported` (no `search_boards` tool), `network`. The same bearer token as
for `open_link` is sent when `NETLOOM_BOARDREPO_TOKEN` is set; without it the request goes out
without the header.

## Evidence (probed 2026-12-09, plain GET with a `netloom-probe` User-Agent)

| URL | Response |
| --- | --- |
| `https://boardrepo.com/` | 200 text/html (Next.js app) |
| `https://boardrepo.com/mcp` | **401 Unauthorized** (needs OAuth bearer token) |
| `https://boardrepo.com/.well-known/oauth-protected-resource` | 200 JSON: resource `https://boardrepo.com/mcp`, scopes `read:public`, `read:own`, `read:org`, `write:own`, bearer via header |
| `https://boardrepo.com/.well-known/oauth-authorization-server` | 200 JSON: authorize `/oauth/authorize`, token `/oauth/token`, dynamic registration `/oauth/register` |
| `https://boardrepo.com/robots.txt` | 200: `Disallow: /api/`, only `Allow: /api/files/*?view=1$` |
| `https://boardrepo.com/sitemap.xml` | 200: about 5,000 board pages of the form `/<owner>/<board>` |
| `https://api.boardrepo.com/` | DNS failure (no such host) |
| `https://boardrepo.com/api/files`, `/api/boards` | 404 |
| `https://boardrepo.com/boards/gyre`, `/api/boards/gyre`, `/api/boards/praneelpa/gyre` | 404 (probed again 2026-12-11) |
| `https://boardrepo.com/praneelpa/gyre` (a public board) | 200 HTML: files list, license, "Download" buttons rendered by script; version shown as `?v=4` |
| `https://boardrepo.com/praneelpa/gyre/download` | 404 |
| `https://boardrepo.com/api/projects/<uuid>/download` | 404 |
| `https://boardrepo.com/api/files/<uuid>` | 403 |
| `https://boardrepo.com/api/files/<uuid>?view=1` | 404 |
| `https://boardrepo.com/api/projects/<uuid>/file?path=Gyre%2FGyre.kicad_pro` | 200 text/plain: the raw file |

Reading of the evidence:

* The page itself only lists files; the one endpoint that returns a raw file
  (`/api/projects/<uuid>/file?path=...`) needs an internal project id scraped from the
  HTML, has no listing and no archive, and is under `Disallow: /api/` in robots.txt.
  Using it would mean scraping against the site's stated rules, so it is not the route.
* BoardRepo's own news post "Connect an AI assistant to your PCB designs" documents the
  MCP server: search public boards, open a board and list its files, read a source file.
  That is the supported way to list and read KiCad files, which is what preview and
  clone need.
* The MCP server uses OAuth with scope `read:public` for public boards.

## Link forms

`boardrepo.com/owner/board`, `https://boardrepo.com/owner/board` (also `www.`), with an
optional version as `?v=4`, `/v/4` or `@4`. No version means the latest; the resolved
version is written to the cache metadata and remembered, so opening the same link again is
served from the cache without a request (until the cache is cleared).

## Cache layout

```
~/.netloom/boardrepo/<owner>/<board>/<version>/
    <KiCad files, relative paths>
    netloom-boardrepo.json     owner, board, version, license, author, upstream
```

Files reach the cache only through `boardrepo.write_board`: relative paths inside the
folder only (no absolute paths, `..` or symlinks), a total-size limit
(`web_tools.MAX_BYTES`), written to a temporary folder under the cache root and moved
into place when complete. `boardrepo.clear_cache` empties the cache.
