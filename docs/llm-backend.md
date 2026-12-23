# LLM backend selection

Every ScribeJay task's one model call goes through `scribejay/core/model.py`.
The default is local Ollama (the local-first design); a cloud backend (Gemini
or OpenRouter) is opt-in per task.

## The privacy tradeoff — read this first

With the default Ollama backend, nothing about your day leaves the Mac mini
at runtime. **Selecting a cloud backend sends that task's gathered input to
the provider** — commit messages, browsing history, AI chat transcripts,
whatever the task feeds the model. That is Google for `gemini`, and for
`openrouter` it is OpenRouter *plus* whichever model provider they route you
to. Switch deliberately, and prefer the per-task override below over the
global one so you only send what you mean to.

## Selecting a backend

Two settings, resolved as
**explicit per-task override → global default → `ollama`**. Set either in
`scribejay settings`, or as an environment variable for one run
([configuration.md](configuration.md)):

- `SCRIBEJAY_LLM_BACKEND` — the global default for every task. Unset (or
  `ollama`) keeps everything local. Set to `gemini` or `openrouter` to route
  all tasks to the cloud.
- `SCRIBEJAY_<TASK_KEY>_BACKEND` — overrides the global for one task only.
  This is the recommended way to use the cloud: point just the task where
  quality matters most at a cloud model, leave the rest local.

Wired task keys: `AI_CHAT_LEARNINGS`, `CALENDAR_COLORIZER`,
`AI_SESSION_TIME_BLOCKS`, `DAILY_CHROME_LEARNINGS`, `DAILY_COMMITS`,
`DAILY_YOUTUBE_LEARNINGS`. (`strava_download` and `daily_correspondence` use
no model at all — pure field mapping, see [architecture.md](architecture.md).)

```
# every task local except calendar_colorizer, which goes to the cloud
SCRIBEJAY_LLM_BACKEND=ollama
SCRIBEJAY_CALENDAR_COLORIZER_BACKEND=gemini
```

There is deliberately **no** fallback to any variable name from the codebase
this split out of — a silent fallback would hide a missed setup. Every run logs the backend
it resolved to and where that came from, on its first line:

```
backend: gemini (from SCRIBEJAY_CALENDAR_COLORIZER_BACKEND)
backend: ollama (default) (from unset)
```

## Applying a change

Settings are read fresh by each launchd job on every run, so a task needs no
restart — the next run picks up the change. To exercise it immediately, run the
task by hand:

```bash
.venv/bin/python -m scribejay.daily_chrome_learnings
```

Verify by reading the task's log — the `backend:` line names the resolved
backend and its source, and a `gemini_chat model=…` or `ollama_chat model=…`
line confirms which one actually ran.

## A failing cloud backend falls back to the local model

If a cloud call fails, `core/model.py` retries the same prompt against local
Ollama rather than letting the task write nothing. Every task inherits this —
it lives at the one model choke point.

On 3–6 September 2026 an empty Gemini prepaid balance returned
`429 RESOURCE_EXHAUSTED` for four mornings, and both learnings tasks produced
no page at all. A local draft is a measurably worse page than a Gemini one
([model-bakeoff.md](model-bakeoff.md) put it 11–1–2 to Gemini across fourteen
blind-read days) and a far better page than none.

Three deliberate limits:

- **It does not read the status code.** A 429 was that outage; a 500, a DNS
  failure or a timeout costs the same morning. Any failure falls back.
- **It only falls back toward local.** Ollama failing raises, because falling
  back outward would send the day's gathered input to a provider you never
  selected. The direction is safe by construction, so there is no setting.
- **A bad backend name still raises.** That is a typo in the config, not an
  outage, and drafting locally would hide it.

You will see it in two places. The task log gets a WARNING naming the failure
and the backend it switched to:

    WARNING gemini failed (HTTPError: 429 RESOURCE_EXHAUSTED …); falling back to ollama

and `logs/usage.jsonl` gets **two** rows — the failed cloud call and the local
one — so the ledger keeps saying which model actually wrote the page
([usage-ledger.md](usage-ledger.md)).

Note that `warm_model` is a no-op for a cloud backend, so a fallback draft runs
against a cold model and is slower than a scheduled local run.

## Gemini config

- Key: `GEMINI_API_KEY` or `GOOGLE_API_KEY` (the SDK checks both).
- `SCRIBEJAY_GEMINI_MODEL` — default `gemini-3.8-flash`. Google limits the 2.x models to accounts that already used them (2026-09-18), so a new key may not reach one.
- `SCRIBEJAY_GEMINI_MAX_OUTPUT_TOKENS` — ceiling on one reply, default 8192.
  Thinking tokens count against it.
- Thinking: a model after gemini-2.x gets `SCRIBEJAY_GEMINI_THINKING_LEVEL`
  (default `low`); a gemini-2.x model gets `SCRIBEJAY_GEMINI_THINKING_BUDGET`
  (default 0) instead. Each is ignored where the other applies, so a budget
  set for a 2.x model does nothing after a switch to 3.x. Measured detail in
  [model-constraints.md](model-constraints.md).
- Timeout: 120s per read, fixed in code (`GEMINI_TIMEOUT_S`), not a setting.
  The SDK's own default is to wait forever.
- Dependency: `google-genai`, imported lazily so a purely local install never
  loads it.

## OpenRouter config

OpenRouter fronts every frontier model behind one OpenAI-compatible endpoint
and one key, which is why it is the only "bring your own frontier model" path
here rather than a separate backend per provider.

- Key: `OPENROUTER_API_KEY`, from <https://openrouter.ai/keys>. It resolves
  through the same layers as every other credential (env var -> Keychain), so
  the settings screen can store it in the Keychain.
- `OPENROUTER_MODEL` — a slug from <https://openrouter.ai/models>, e.g.
  `anthropic/claude-sonnet-5.6` (the default) or `openai/gpt-5`. A wrong slug is
  an HTTP error naming the slug, not a silent substitution.
- `OPENROUTER_MAX_OUTPUT_TOKENS` — ceiling on one reply, default 8192.
- Dependency: none. It is `requests`, which is already required.
- **It is billed per token.** The `backend:` line and the
  `openrouter_chat model=… served=…` line together say what you paid for on
  every run — `served` is what OpenRouter actually routed to, which need not
  be the slug you asked for.

### Using an OpenRouter preset

A [preset](https://openrouter.ai/settings/presets) bundles a model choice,
provider routing, a system prompt and generation parameters under one slug, and
OpenRouter accepts it *in place of* a model. So it needs no code here — set
`OPENROUTER_MODEL` to the slug with its `@preset/` prefix:

```
OPENROUTER_MODEL=@preset/free-model-preset
```

The `served=` half of the log line is what tells you where the preset actually
sent you:

```
openrouter_chat model=@preset/free-model-preset served=dots-studio/dots-3-note-preview:free
```

**A request parameter beats the preset's copy of it.** OpenRouter shallow-merges
the two and the request wins, so the `max_tokens` ScribeJay always sends
overrides a preset's own output cap, as does `reasoning` on a `think=False`
call. The preset's model, routing and system prompt are unaffected. If a preset
aims at free models with small output caps, lower
`OPENROUTER_MAX_OUTPUT_TOKENS` to match rather than expecting the preset to
supply it.

Reasoning is left at the model's own default, except on a call that passes
`think=False` (every template-filling call — see
[model-constraints.md](model-constraints.md)), which sends
`reasoning: {enabled: false}`. Sonnet 5.6, the default, cannot turn reasoning
off, so it gets `reasoning: {effort: low}` instead. Reasoning tokens are billed and, on some
models, drawn from the same output budget, so a reasoning model left on can
return an empty draft. That case logs a WARNING naming it rather than writing
a blank page quietly.

## Adding another provider

Add a `_<provider>_chat` function in `scribejay/core/backends/<provider>.py`
with the same signature and canonical return shape as
`_ollama_chat`/`_gemini_chat`/`_openrouter_chat`, and a branch in
`model._llm_chat`. Add its rows to `core/schema.py` (the key with
`secret=True`) and the new value to `SCRIBEJAY_LLM_BACKEND`'s `choices`, and
an egress guard to `tests/conftest.py`. Every provider quirk stops inside its
own `_<provider>_chat` — message shape, output format, the `think` translation
— so that no caller can tell which backend answered.

Most of the time you do not need to: OpenRouter already reaches the model,
and a direct provider backend only earns its place when you need something
OpenRouter does not pass through.

## Related

- [architecture.md](architecture.md) — the pipeline shape and the one
  model-call choke point
- [model-constraints.md](model-constraints.md) — `think=False`, budget, and
  the other small-model rules that apply regardless of backend
- [model-bakeoff.md](model-bakeoff.md) — what the local model actually costs
  the two learnings pages, and why the fallback is a fallback rather than a
  move
