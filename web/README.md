# netloom web client

Node 22 LTS is the supported toolchain (`npm test`, `npm run typecheck`,
`npm run build`, `npm run e2e` all pass). Node 25 currently breaks the
build (rollup native binding); stay on 22.


## Build check

`npm run build` ends by writing `dist/build-record.json` (git commit and a
hash of `src/`, `index.html` and `package-lock.json`, via
`scripts/netloom/web_build.py`; needs `python3`). The server compares it with
the checkout: on start-up and on each `/v6/` load it logs a stale build, and
`GET /api/v1/build` reports it. When `dist/` is older than the sources, the
app shows a banner. Clear it with, from the repository root:

    npm --prefix web run build
