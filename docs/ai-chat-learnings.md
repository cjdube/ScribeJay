# AI chat learnings — how it works

A daily unattended task that reviews the prior day's chats with AI agents and
writes a brief **Accomplished / Learned** summary of each into the user's Obsidian
vault — outcomes and takeaways, not the back-and-forth. It follows the same
gather → compact → local model → persist shape as the other daily learnings
tasks (`daily_chrome_learnings`, `daily_youtube_learnings`).

Code: `scribejay/ai_chat_learnings.py` (the task),
`scribejay/sources/transcripts.py` (reading + compacting the four sources).

## Why there's no "past chats" API

There is no supported API used here to fetch consumer chat history. Claude Code,
Codex Desktop and Google Antigravity leave local session logs; the Gemini website
needs a manual export. This
capability uses only what lands on disk locally, which keeps it ToS-clean and
local-first. The Codex and Antigravity layouts are observed private formats
rather than documented APIs, so their readers warn and skip when the expected
shape drifts.

## The four sources

- **Claude Code sessions** — Claude Code writes every session to
  `<CLAUDE_CONFIG_DIR>/projects/<slug>/<uuid>.jsonl` as an append-only log of
  JSON events (`CLAUDE_CONFIG_DIR` defaults to `~/.claude`).
  Sessions a headless agent started on its own are not the user's work, so both Claude readers skip any whose working directory is inside `SCRIBEJAY_EXCLUDED_SESSIONS_DIR` (default `~/Projects/.wren-builds`, the build-worktree root). The match is on the project folder name — Claude Code's encoding of the working directory, every non-alphanumeric character replaced by `-` — so it costs a string comparison and never a file read.
  For a given day, `fetch_claude_sessions` reads every session with activity that
  day (across all projects), keeping only role=user/assistant **text** — tool
  calls, tool results, subagent sidechains, thinking blocks, and injected
  `<system-reminder>` spans are all dropped. A session spanning several days is
  summarized once per day it was active ("new or revisited that day"), carrying
  only that day's turns. An append-only-log mtime prefilter skips files last
  written before the day began, so a 14-day backfill doesn't re-parse the whole
  history 14 times.
- **Codex Desktop sessions** — Codex writes JSONL logs under
  `<CODEX_HOME>/sessions/YYYY/MM/DD/` (`CODEX_HOME` defaults to `~/.codex`).
  `fetch_codex_sessions` keeps only top-level tasks the user directly started
  (`session_meta.payload.thread_source == "user"`). Imported chat history,
  onboarding, guardian reviews, and subagents are skipped before their bodies
  are read. This matters because Codex can
  [import and sync recent work from other agents](https://learn.chatgpt.com/codex/import);
  treating every local file as a Codex chat would duplicate that material.
  Within a kept task, only user `input_text` and assistant
  `commentary`/`final_answer` `output_text` are retained. Developer instructions,
  injected environment/plugin/task context, reasoning, tools, and events are
  dropped. Codex CLI is not covered by this v1 reader.
- **Google Antigravity conversations** — Antigravity writes one JSONL log per
  conversation under `~/.gemini/antigravity/brain/<id>/.system_generated/logs/`
  (`~/.gemini/antigravity-ide` for the older IDE build).
  `fetch_antigravity_sessions` reads `transcript_full.jsonl`, or
  `transcript.jsonl` where that is all there is, because the short one cuts each
  message at about 4,000 characters. It keeps the text inside `<USER_REQUEST>`
  and the visible replies; tool calls, tool output, thinking and system messages
  are dropped. A conversation with no user message is a helper agent another
  conversation started, so it is skipped. The project name and title come from
  Antigravity's `conversation_summaries.db`, opened read-only; if that cannot be
  read the chat still appears, under `unknown`. A model other than Gemini picked
  inside Antigravity is read the same way.
- **Gemini drop folder** (`SCRIBEJAY_GEMINI_CHATS_DIR`, default
  `~/ScribeJay/gemini_inbox`) — the Gemini website has no local footprint, so drop an exported
  conversation (`.md`/`.txt`/`.json`, one file per chat) into this folder and it
  gets summarized once. `ai_chat_learnings_state.json` in `~/.scribejay` (or in
  `config/`, on a checkout that predates packaging and already has one there)
  records processed filenames (by mtime) so re-runs never re-summarize the same
  file. A file is recorded only once its page is in the journal folder — a draft
  that went out by email instead leaves it unrecorded, so the next run picks it
  up again. Files are never modified or deleted. Only the normal "yesterday" run reads the folder —
  backfill runs skip it (a drop file has no reliable per-day date).

## Output

One file per day, `AI-Chat-Learnings-<date>.md`, written to `LEARNINGS_DIR` (the
journal folder, default `~/ScribeJay`), with one section per session:

```
## AI Chat Learnings: July 12, 2026

### Claude · ScribeJay · fix-the-slug-lint · 4:34 AM
**Accomplished**
- ...
**Learned**
- ...

### Codex · ScribeJay · 11:12 AM
**Accomplished**
- ...
**Learned**
- ...

### Antigravity · VibeFoundry · Analyzing Software Factory Architecture · 5:41 AM
...

### Gemini · <filename>
...
```

Python owns the day math, chronological ordering across Claude, Codex
and Antigravity, section headers (project, Claude's slug or Antigravity's title
when present, and start time),
and file assembly; the model only writes the bullets, against a fixed template.
Each session is one bounded model call (`AI_CHAT_LEARNINGS_MAX_CHARS`, default
12000 chars, head+tail if longer) — a small, focused prompt the on-device model
handles reliably.

A day with no chats, or where every summary came back "None", writes nothing
(keeps the folder clean). If the write fails — e.g. `LEARNINGS_DIR` points
somewhere that doesn't exist — the draft is emailed and a phone alert pushed, so
an entry is never silently lost (same contract as the other learnings tasks).

## Backfilling

```bash
.venv/bin/python -m scribejay.ai_chat_learnings                    # yesterday (all sources)
.venv/bin/python -m scribejay.ai_chat_learnings --backfill 14      # each of the last 14 days, one process
.venv/bin/python -m scribejay.ai_chat_learnings --date 2026-06-29  # one day (all but the drop folder)
```

`--backfill N` runs the per-day logic once for each of the last N days (every
source but the drop folder), oldest first, each writing its own dated file. The drop folder is
skipped because a drop file has no reliable per-day date. Model calls are
sequential, never parallel. To be even gentler on the on-device model, backfill
day-by-day with `--date` in separate processes; both write the same
`AI-Chat-Learnings-<date>.md`.

**A re-run drops that day's Gemini sections.** The morning run is the only one
that reads the drop folder, and it marks each chat done once the page is in the
vault. `--date` or `--backfill` over a day that already has a page rewrites it
from the session logs alone. Copy the page first if its Gemini part matters.

## Safety

Transcript text is untrusted input — it contains web/tool output that may carry
prompt injection. The task only reads local files and writes markdown (no gated
or consequential tools), and the summarizer treats transcript content as data,
not instructions. Runs on the local model by design; `SCRIBEJAY_AI_CHAT_LEARNINGS_BACKEND`
can opt into the cloud, but that would send transcript text off-device.

**Secrets are redacted before the model sees a transcript.** A key you pasted,
or one the assistant quoted back, would otherwise reach the summary, then the
page, then everything that reads the vault. `_compact` in
`scribejay/sources/transcripts.py` — the one step every Claude, Codex, Antigravity
and Gemini transcript passes through — replaces anything shaped like a known credential
with `[redacted]`: Anthropic, OpenAI and OpenRouter keys, Stripe live keys,
GitHub tokens, AWS access key ids, Google API keys, Slack tokens and private-key
PEM blocks (`redact_secrets` in `scribejay/core/text.py`). The log records how
many, never what. It matches shapes only, so a plain password or a key with no
known prefix still gets through. AI session time blocks share the same step.
