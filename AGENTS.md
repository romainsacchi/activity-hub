# Activity Browser — Agent Guide

Activity Hub is a local browser application for life cycle assessment with Brightway.

**Start here for how agent docs are organized:** [`.agents/README.md`](.agents/README.md).

Be concise and actionable. Prefer small, localized changes. Large refactors need human review.

## Agent skills

### Issue tracker

Local markdown under `.scratch/` (gitignored). See `.agents/issue-tracker.md`.

### Domain docs

Single-context: root `CONTEXT.md` + `adr/`. See `.agents/domain.md`.

### Development workflow

New work is sized **S / M / L**. See `.cursor/rules/development-workflow.mdc`. If unsure which tier, ask the user. For M/L, pause and ask the user to invoke the next slash skill (`/grill-with-docs`, `/to-spec`, `/to-tickets`, `/implement`, `/code-review`) rather than improvising those steps.

## Architecture

- Start the local service with `activity-hub` or `python -m activity_browser`. Read [ADR 0022](adr/0022-local-web-interface.md) for changes to startup, Project compatibility, jobs, or workspace handoffs.
- Put HTTP routes, Project session logic, and orchestration in `activity_browser/web/`. The browser interface is in `activity_browser/web/assets/`.
- Put reusable Brightway and scientific logic in `activity_browser/bwutils/`. Use Brightway APIs for mutations and preserve the signals those APIs expose.
- Use [activity metadata helpers](activity_browser/bwutils/activity_metadata.py) for labels and tabular reads. Pass a dataframe or lookup callback to calculation helpers. Use the Brightway node proxy for writes and live data.
- Use [Settings](activity_browser/bwutils/settings.py) for existing preferences and follow the web preferences module for browser settings.
- Keep upstream patches in `activity_browser/mod/` narrowly scoped and document why each is needed.

## Domain language

Use terms from [`CONTEXT.md`](CONTEXT.md). Read relevant ADRs in `adr/` before changing architecture-sensitive areas.

## Plugins (placeholder)

Plugin architecture is being redesigned. Do not harden or invent a plugin API contract here. When the new design is decided, document it in this section, an ADR, and the relevant module README.

## Deferred imports

Preserve lazy imports on startup and worker dispatch. Follow the surrounding code when introducing a heavy scientific dependency.

## Testing

Use `@bw2test` for isolated Brightway Projects. Use [the web integration tests](tests/test_web_preview.py) for browser-facing API behavior, and [Chromium smoke](packaging/smoke-web.py) for browser interactions, downloads, and installed launchers. See [test setup and fixture options](tests/README.md) before running the suite.

## CI and packaging (pointers)

Agents should not assume Linux-only or a single Python version. Details live in the workflow files; summary:

- **Tests:** `.github/workflows/testing.yaml` — pytest on Ubuntu / Windows / macOS × Python 3.11–3.14; install via `pip install .[testing]`.
- **Stand-alone executables:** `.github/workflows/build-executable.yml` on PR into `main`, or manual dispatch (prefer `dev`). Windows Inno Setup, macOS unsigned DMG, Linux AppImage. Promote via Release Stand-alone — see `packaging/README.md` and ADR-0015.
- **Conda recipe (in-repo):** `packaging/conda/` (not a root `recipe/`). Freeze entrypoints stay at repo root; see `packaging/README.md`.
- **Workflow overview:** `.github/workflows/README.md` (testing, canary, deploy, executables, releases).
- **Branches:** feature work → PR into `dev`; land on stable via `dev` → `main`; public versions via semver tags. See `CONTRIBUTING.md` and ADR-0017.
- **Opening a PR:** invoke `/PR` (`.cursor/skills/pr`) — branch check, PR body, exactly one changelog label plus optional area labels.
- **Dev deps / extras:** `pyproject.toml` (`[project.optional-dependencies]`).

## AB docs (`docs/`)

- **Audience / voice:** `docs/` is the GitHub Pages site for **AB users (LCA practitioners)**, not for agents or programmers (ADR-0018).
- **Read** `docs/` when AB or UI behavior matters.
- After behavior-changing work, **check** whether `docs/` needs updating; if yes, edit and **edit-then-flag** (list the `docs/` changes and ask the user to confirm). Ask first only for large rewrites or undecided AB behavior.
- Put implementation / agent detail in `adr/`, `.agents/`, module READMEs, or this file — not in practitioner-facing pages.

## Safety for AI edits

- Small, localized changes preferred.
- When changing stateful behavior (settings, databases, signals), update or add tests and keep the same signal contracts.
- Preserve deferred-import and `mod/` patching patterns unless an ADR says otherwise.
- Do not invent plugin APIs (see placeholder above).
- **Never create a git commit unless the user explicitly asks to commit.** Slash skills that mention committing (e.g. `/implement`) do not override this — leave changes uncommitted until the user requests a commit.

## Useful references

- Domain glossary: `CONTEXT.md`
- Agent docs map: `.agents/README.md`
- ADRs: `adr/`
- AB docs (LCA practitioners): `docs/`
- Contributing / branching: `CONTRIBUTING.md`
- Module notes: `activity_browser/bwutils/README.md`, `activity_browser/mod/README.md`
- Tests: `tests/README.md`, `tests/conftest.py`
