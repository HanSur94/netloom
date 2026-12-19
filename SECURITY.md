# Security

Netloom runs on your machine and has no login: whoever can reach its port can read and change
your projects. It therefore listens on `127.0.0.1` only. Session sharing opens a second listener
on your LAN with PINs and roles but without TLS; use it only on networks you trust.

## Reporting a vulnerability

Please report security problems privately through GitHub:
**[Report a vulnerability](https://github.com/HanSur94/netloom/security/advisories/new)**
(Security tab > Report a vulnerability). Do not open a public issue for them.

Include what you found, how to reproduce it, and the Netloom version (`netloom version`).
You will get an answer within a week. Fixes go into the next release, and the advisory names you
unless you prefer otherwise.

## Supported versions

Only the newest release gets security fixes. `netloom update` installs it.
