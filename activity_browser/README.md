# Activity Hub package

The package entry point starts the local service or dispatches a background worker. The browser interface opens in the default browser.

- `web/` contains the loopback service, browser assets, Project sessions, and worker routing.
- `bwutils/` contains shared Brightway and scientific operations.
- `mod/` contains narrowly scoped upstream compatibility patches.
- `static/` and `templates/` contain packaged resources and user-facing file templates.

See [ADR 0022](../adr/0022-local-web-interface.md) for the browser architecture and desktop Project compatibility.
