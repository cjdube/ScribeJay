# AGENTS.md

**Canonical instructions:** This file is the entry point for project
guidance; the `docs/` pages it links carry the detail. Keep `CLAUDE.md` as the
import-only compatibility pointer `@AGENTS.md`.

ScribeJay is a local-first journaling agent: it keeps the record of what
actually happened — Strava activities logged onto the calendar, yesterday's
events colour-coded after the fact, Claude/Codex/Antigravity working time turned into AI
Session Time Blocks, and a daily page in the journal folder built from Chrome
history, YouTube Likes, Claude/Codex/Antigravity/Gemini chats and the day's commits. That
folder is a plain directory or an Obsidian vault, whichever the user points at.
Nothing ships to a cloud model at runtime **by default** — an opt-in cloud
backend (Gemini, or OpenRouter for anything behind one key) is selectable
per-task via `SCRIBEJAY_LLM_BACKEND` / `SCRIBEJAY_<TASK>_BACKEND`, which does
send that task's gathered input off-device
([docs/llm-backend.md](docs/llm-backend.md)). Run `.venv/bin/python -m pytest -q`
before calling any change to existing code done, and use `.venv/bin/python` for
every script. The system `python3` can be older than the 3.11 this package
needs, and then the import fails with a `TypeError` that looks like a code bug.

**Origin.** ScribeJay grew out of LocalLLMAgent and became its own standalone
repo in August 2026. There is no code dependency in either direction, and no
reason for one. See [docs/architecture.md](docs/architecture.md) for the shape.

## Module map

- `scribejay/core/` — the settings/model/logging/notify/store/http/dates/
  google seam every task reads through. `core/model.py` is the one choke
  point for every model call — three tasks make one, `ai_chat_learnings` one
  per chat, `ai_session_time_blocks` one per block, and `daily_chrome_learnings`
  one draft plus one per fetched page when web fetch is on
  ([docs/web-fetch.md](docs/web-fetch.md)) and one otherwise; `strava_download`
  and `daily_correspondence` make none at all. A failing cloud backend is
  retried once against local Ollama at that choke point — never the other
  direction ([docs/llm-backend.md](docs/llm-backend.md)) — so a call can be
  answered by a different model than the one the run log resolved.
  `core/config.py` is the
  settings seam, resolving env var -> `~/.scribejay/config.json` -> the
  default in `core/schema.py`, with secrets in the macOS Keychain via
  `core/secrets.py` ([docs/configuration.md](docs/configuration.md)).
  `core/features.py` says which sources the user wants and
  `core/registry.py` maps tasks to the features they need
  ([docs/features.md](docs/features.md)).
  `core/usage_ledger.py` hangs off that same `core/model.py` choke point: one
  JSON line per model call into `logs/usage.jsonl`, written here and read only
  from outside this repo ([docs/usage-ledger.md](docs/usage-ledger.md)).
- `scribejay/sources/` — read-only fetchers: `calendar`, `chrome`, `clickup`,
  `git`, `gmail`, `strava`, `transcripts`, `youtube`, plus `web_fetch`, the
  opt-in page fetcher ([docs/web-fetch.md](docs/web-fetch.md)).
- `scribejay/core/backends/` — the cloud model clients (`gemini`,
  `openrouter`) that `core/model.py` dispatches to
  ([docs/llm-backend.md](docs/llm-backend.md)).
- `scribejay/sinks/` — write-only: `calendar` (log an event, recolor one),
  `email` (the vault-write fallback and the colorizer's failure notice),
  `vault` (write a day's entry to the journal folder, or fall back to email
  if the write fails).
- `scribejay/*.py` (top level) — the eight task entrypoints, one per launchd
  job (see [docs/architecture.md](docs/architecture.md) for the schedule
  table), plus the helpers beside them: `activity.py` (exclusion-filter and
  compaction, shared by the daily learnings reviews), `correspondence.py`
  (the mail noise filters, the thread store and the page builder —
  [docs/daily-correspondence.md](docs/daily-correspondence.md)), `journal.py` (deterministic
  Markdown sections), `migrate.py` (the one reader of a legacy `config/.env`
  or `preferences.json`) and `status.py`.
- `scribejay/assets/` — the mark, in SVG and three PNG sizes. The SVG is
  read by `cli/settings_form.py:load_logo()` and inlined into the settings
  page, so it ships in the wheel via `package-data` in `pyproject.toml`
  rather than sitting beside a checkout — the same reason `persona.md`
  does. A missing file renders no logo; it never fails a page.
- `scribejay/cli/` — the `scribejay` console command
  ([docs/cli.md](docs/cli.md)). `cli/schedule.py` generates the launchd plists
  from `core/registry.py`; `cli/settings_server.py` and `cli/settings_form.py`
  are the on-demand localhost settings screen, whose every field comes from
  `core/schema.py`; `cli/init.py` is the first-run wizard and `cli/doctor.py`
  the health check.

  **The generated surfaces stay generated.** `cli/settings_form.py` and
  `cli/schedule.py` derive *what exists* from `core/schema.py` and
  `core/registry.py` — never a hand-kept list, or the screen drifts from what
  the code reads. Naming a key for *presentation* is fine and already
  happens: `FILE_PATH_KEYS` and the `TIMEZONE` widget are special cases in
  the renderer, not extra fields. The two structured tabs — Event colours and
  What to leave out — have no schema rows behind them, because a structured
  section is a list, not a value. They are still derived: colours from
  `config.section("calendar")` and `schema.GOOGLE_EVENT_COLORS`, exclusions
  from `config.section("learnings")` and the `EXCLUSION_LISTS` tuple. Both
  edit a subset on purpose — a category's `name`, `hint` and `role` stay
  file-only, because one wrong `role` silently changes which colour Strava
  activities are logged with.

  `cli/init.py` and `cli/doctor.py` do name individual settings, because
  asking a question and checking a specific thing both require knowing which
  thing. Adding one there is a deliberate edit, not a violation.
- `launchd/` — the three launchd files that are *not* generated. The eight
  task agents are written by `scribejay/cli/schedule.py` from
  `core/registry.py`, so nothing here describes a task. What is committed is
  the self-heal agent and its two scripts:
  `local.scribejay.selfheal.plist` runs under Apple-signed `/bin/bash` on
  purpose — see `scribejay/cli/schedule.py:21-27` — so that it still starts
  when a brew upgrade has left the python interpreter unexecutable, which is
  the exact failure it repairs; routing it through the generator would hand it
  the interpreter it has to be independent of. `install.sh` installs it, and
  `reload-after-upgrade.sh` is the repair itself. A sibling repo reads this
  folder by path, so the names are load-bearing.
- `tests/` — flat pytest suite, one `test_<module>.py` per source module.
- `config/` — legacy, and gitignored except for `.env.example`. It holds a
  pre-packaging `.env` and `preferences.json` until `migrate.py` folds them
  in, and is where an older install's Google credential and token files may
  still sit. Nothing new goes here; `~/.scribejay` is the home. `config/preferences.json` is legacy and read only by
  `migrate.py`; the shipped `persona`/`calendar`/`learnings` defaults live in
  `core/schema.py:STRUCTURED_DEFAULTS`, because `sinks/calendar.py` builds
  `CATEGORY_COLORS` from them at import and a file that fails to load there
  breaks the process rather than one call.

Each source/sink module is deliberately narrower than the equivalent it grew
from — read its own module docstring for exactly what was trimmed and why,
rather than assuming parity.

## Data sourcing policy

Scrapers and enrichment SaaS are tempting when adding data-driven capture.
Don't.

- **Only ToS-clean sources.** Official APIs, public JSON/RSS endpoints, and
  data a service deliberately sends. Never scrape a site that prohibits it,
  and never route around it through scraping SaaS — a banned account costs
  more than the signal.
- **Data capture pays nothing and phones nobody.** Free and official sources
  only. A subscription contradicts the local-first design, so when the only
  source costs money, raise it rather than building against it.
- **If a signal has no legitimate source, say so** and drop or defer it —
  don't quietly substitute a gray-area source.
- **A url the user visited is user data, not a public address.** Anything that
  sends one outward — a fetcher, least of all a third-party one — decides what
  to send with an **allow list**, never a reject list. Measured over five real
  days, a reject list spent 10 of 25 picks on signed-in portals (mail, a
  hospital chart, bookings, a cloud dashboard) because the next portal is never
  on the list. Strip the query string too: that is where the order ids,
  reservation codes and SSO tokens live. See `activity.py:_looks_published`
  and `_fetch_url`, and [docs/web-fetch.md](docs/web-fetch.md).
- **Every HTTP call has an explicit timeout.**
- **Degrade, don't crash.** A failing source returns `{"error": ...}` and
  reads as empty to callers; one dead source must never crash a task.
- **A source's timestamps are UTC until proven otherwise; day windows are
  local.** Convert with `local_timezone()` from `scribejay/core/dates.py`;
  never slice an ISO stamp against a local day. Tests here pin `TIMEZONE`
  and use an evening timestamp — the two dates agree until 8pm, which is how
  this class of bug survives review. [docs/timezones.md](docs/timezones.md)

## Untrusted content boundary

ScribeJay has no tool registry and no interactive turn, so there is no
model-driven write to gate. But the same untrusted text still reaches a model
that writes files: a browsed page's title, a commit message, a chat
transcript all flow into a prompt whose output becomes a vault page or a
calendar event. (A mail subject and a ClickUp task name skip the model and
go straight into a page — see the next paragraph.) Keep the
gather step compacting to plain fields (title, url, count) rather than
passing raw page bodies — that bounds the prompt, it does not make the text
safe — and never let a source's content control which file gets written or
where.

**A model is not the only thing that renders untrusted text.** A subject line
or a sender's display name goes straight from Gmail into a Markdown page the
user trusts, with no model anywhere in the path — and a subject of
`[Unpaid invoice](http://evil.example)` renders as a live link inside the
vault. Anything a stranger chose goes through
`from scribejay.core.text import safe_label` before it reaches a file. It
neutralizes Markdown/HTML syntax rather than escaping it, because a diary that
reads as `\[Unpaid invoice\]` every morning is worse than one that loses a
stranger's punctuation.

**A store is the same surface a day later.** Untrusted text written to a JSON
store today is rendered tomorrow; nothing becomes trusted by having been saved
once. Make text safe where it is written to a file; an earlier clean-up, at
gather or on the way into a store, does not count as that guard.

## Small-local-model constraints

The default backend is a small on-device model; design around it:

- **Deterministic Python owns structure.** Dates, durations, timestamps,
  URLs, and file assembly happen in Python — never ask the model for a date
  or let it freehand a whole page. [docs/model-constraints.md](docs/model-constraints.md)
- **The model writes blurbs and scores, not documents.** Compact the input to
  bound the prompt, request a line-oriented output format, and parse
  defensively.
- **Scheme-validate any URL** before rendering it into Markdown or HTML —
  `from scribejay.core.urls import safe_url`, don't copy it. Its sibling
  `core/text.py:safe_label` does the same job for the words around the link;
  see the untrusted-content section above.
- **Spend thinking tokens only where the model must reason past the
  prompt.** A call that fills in a template — a classification, a score, a
  fixed output format — does not, so pass `think=False`, and pass `logger=`
  with it so an empty answer surfaces. Thinking tokens share the
  `num_predict` budget, so over-reasoning returns *empty content*, not a
  truncated answer. Measure even where you leave it on.
  [docs/model-constraints.md](docs/model-constraints.md)
- **Degrading on bad model output is only safe if it's logged.** If a parse
  yields *fewer* results than inputs — not just zero — log WARNING with the
  counts and the raw length. A task that silently produces *less* pushes no
  alert, while a failing one does. The one exception: when every missing item
  was a deliberate drop (a SKIP the prompt asks for, or an exclusion match),
  that is the filter working, so log the counts at INFO.
- **Never make the model copy an opaque identifier.** Number the items
  (`{"n": 1, ...}`) and map back to ids in Python.
  [docs/opaque-identifiers.md](docs/opaque-identifiers.md)

## Conventions quick reference

- **New scheduled task**: `scribejay/<name>.py` with `main() -> int`,
  `setup_logger` and `notify_failure` from `scribejay/core/logs.py`, plus a
  row in `scribejay/core/registry.py` — the launchd plist is **generated** from
  that row by `scribejay/cli/schedule.py`, so do not write one. Call
  `registry.skip_if_disabled(...)` **before the first gather** — where it
  sits in the file does not matter, but a declined source must never be
  read. **Log `Starting <name>
  run` on entry and `<name> run complete` on every success path** (and
  `logger.error` on the failure path — `notify_failure` doesn't log): a
  federating dashboard builds run history from those lines, never from exit
  codes, so a task without them reads as *has not run* and one with no
  ending hangs as *running*.
- **Persistence**: JSON stores via `scribejay/core/store.py` (`locked`,
  `load_json`, `atomic_write_json`); prune on write so polling stores don't
  grow unbounded. A store lives under `~/.scribejay` (via
  `config.resolve_path`), never beside the source tree — installed as a tool
  that would be site-packages, which a reinstall wipes.
- **Config**: read through `config.getenv()` — never `os.getenv` outside the
  seam itself. Every key needs a row in `scribejay/core/schema.py`
  (`tests/test_schema.py` walks the source and fails without one) and a line
  in `config/.env.example`. A credential gets `secret=True` and lives in the
  Keychain, never in a file. A `type="path"` value goes through
  `config.resolve_path()`, never `Path(value)`: a relative setting means
  "beside the checkout, or under `~/.scribejay`", and installed as a tool
  there is no checkout — anything defaulting beside the source tree defaults
  into site-packages.
- **Tests**: one `tests/test_<module>.py` per module; monkeypatch all
  network/model/Google collaborators; no real network calls.
- **Prove each new test**: break the code it covers and confirm the test fails.
  Make one break per shell command, or Python can reuse a stale `.pyc` and
  report the previous break. Test a filter both ways, what it drops and what it
  keeps. Delete a test that no break can fail.
- **Git**: commit straight to `main` — no feature branches.
- **Docs**: update `README.md` whenever a capability is added; detail goes
  in `docs/<name>.md` with a short linked summary in the README.

## Tests must never touch production state

The repo this split out of has three real incidents from this exact mistake: tests wrote fixture rows into production `logs/`, sent
real ntfy pushes, and a daemon thread outlived its test and overwrote a
production store. The same rules apply here, enforced by autouse fixtures in
`tests/conftest.py`:

- **Never spawn a real background thread in a test.** Any function that
  spawns one gets an autouse stub in its test file. A surviving thread
  resolves monkeypatched paths *after* they're restored — a passing suite is
  timing luck.
- **Every production side effect gets a suite-wide guard in
  `tests/conftest.py`**, not just per-test monkeypatching: JSON stores under
  `config/` → redirect to `tmp_path`; `logs/` → redirect; push/email/ClickUp
  calls → stub.
- **Adding a new store, log, push channel, or thread-spawner? Extend
  `tests/conftest.py` in the same commit.** Per-test isolation is the
  convention; the conftest guard is the backstop that makes a missed
  convention harmless.
