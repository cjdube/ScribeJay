"""Every ScribeJay setting, described once.

This table is the single source of truth for four consumers that would
otherwise drift apart:

1. `scribejay/core/config.py` — resolves a value and supplies the default.
2. `scribejay/migrate.py` — knows which keys are secrets and must go to the
   Keychain rather than into `~/.scribejay/config.json`.
3. The setup wizard (Phase 6) — asks the questions in `feature` order.
4. The web settings screen (Phase 5) — renders a form from `label`, `help`,
   `type` and `choices`, and shows secrets as write-only fields.

Adding a setting means adding one row here. `tests/test_schema.py` asserts the
reverse direction too: every literal key `config.getenv()` reads in the source
tree has a row, so a new call site cannot quietly acquire an undocumented
setting with an inline default.

**Secrets never land in the settings file.** A row with `secret=True` is resolved
through `scribejay/core/secrets.py` (the macOS Keychain) by
`scribejay/core/http.py:resolve_key`, and the settings file holds no copy —
which is what makes `~/.scribejay/config.json` safe to back up or copy between
machines.

`default` is stored as the string an environment variable would carry, not as
a typed value, because the environment layer is a string layer and one
representation is easier to reason about than two. Callers coerce at the point
of use, exactly as they did when they called `os.getenv` directly.
"""

import copy
import os
from dataclasses import dataclass
from pathlib import Path

# Feature keys. A feature is a capability a user can switch off; Phase 3's
# task registry maps each task to the features it needs. Listed here because
# the schema is what the wizard and the settings screen group by.
FEATURES = (
    "core",         # always on: timezone, logs, model routing, output location
    "google",       # Google OAuth: calendar, gmail, youtube
    "chrome",
    "transcripts",  # Claude Code / Codex / Antigravity / Gemini chat sessions
    "git",
    "strava",
    "clickup",
    "notify",       # ntfy push alerts
)


@dataclass(frozen=True)
class Setting:
    """One configurable value.

    `key` is the environment-variable name and the identifier every consumer
    uses. `section` and `name` are where it lives in `~/.scribejay/config.json`
    — spelled out rather than derived from `key`, because the mechanical
    derivations all produce at least one ugly or ambiguous name
    (`SCRIBEJAY_LLM_BACKEND` would become `scribejay_llm_backend` under a
    lowercase rule, inside a `[model]` table that already says so).
    """

    key: str
    section: str
    name: str
    label: str
    help: str
    type: str = "str"          # str | int | float | bool | path | choice
    default: str | None = None
    # For a default that sits inside config_home(): the trailing part only.
    # A row is built once, at import, and SCRIBEJAY_CONFIG_DIR can move after
    # that — a test does exactly this — so the join belongs in default_for(),
    # not here. Mutually exclusive with `default`.
    default_under_config_home: str | None = None
    feature: str = "core"
    secret: bool = False
    choices: tuple[str, ...] = ()


# Defaults that are computed from the running machine rather than written out,
# so the schema and the module that used to own the constant cannot disagree.
_HOME = Path.home()

def config_home() -> Path:
    """ScribeJay's own directory, and the answer to "where does a path default
    point when there is no checkout to point at". Installed with
    `uv tool install`, the package sits in site-packages, so anything
    defaulting beside the source tree would default somewhere read-only that
    no user can find.

    Lives here rather than in core/config.py, which imports this module.
    `config.config_dir()` delegates to it so there is exactly one reader: two
    copies of this line drifted apart once already, one frozen at import and
    one read live, and only the frozen one was wrong.

    Read on every call, never cached — tests point SCRIBEJAY_CONFIG_DIR at a
    throwaway directory, and a value captured at import would answer for the
    developer's real home for the rest of the process.
    """
    return Path(os.environ.get("SCRIBEJAY_CONFIG_DIR") or (_HOME / ".scribejay"))


SETTINGS: tuple[Setting, ...] = (
    # ---- core ---------------------------------------------------------------
    Setting(
        key="TIMEZONE", section="core", name="timezone",
        label="Timezone",
        help="IANA timezone name, e.g. America/New_York. Leave empty to read "
             "the Mac's own timezone. Sources report UTC; day windows are local.",
        default=None,
    ),
    Setting(
        key="SCRIBEJAY_KEYCHAIN_SERVICE", section="core", name="keychain_service",
        label="Keychain service",
        help="The macOS Keychain service every ScribeJay credential is filed "
             "under. Change this only to keep a second install's credentials "
             "apart: the existing items stay under the old name, so every key "
             "reads as not set until you paste them in again.",
        default="com.scribejay",
    ),
    Setting(
        key="SCRIBEJAY_LOGS_DIR", section="core", name="logs_dir",
        label="Log directory", type="path",
        help="Where each task writes its run log. One file per task. The "
             "file names are the task names and must not change: run history "
             "is keyed off them.",
        default_under_config_home="logs",
    ),
    Setting(
        key="SCRIBEJAY_USAGE_MAX_BYTES", section="core", name="usage_max_bytes",
        label="Usage ledger size trigger", type="int",
        help="How big logs/usage.jsonl — one line per model call — may grow "
             "before a write prunes it. Size is only the trigger; the rule is "
             "the retention window below.",
        default="5000000",
    ),
    Setting(
        key="SCRIBEJAY_USAGE_RETENTION_DAYS", section="core",
        name="usage_retention_days",
        label="Usage ledger retention (days)", type="int",
        help="How much model-call history the usage ledger keeps once a prune "
             "is triggered. Rows older than this are dropped.",
        default="90",
    ),
    Setting(
        key="LEARNINGS_DIR", section="output", name="learnings_dir", type="path",
        label="Journal folder",
        help="Where the daily pages are written — a plain folder or an "
             "Obsidian vault. ScribeJay will not create it: a missing folder "
             "means the path is wrong, and writing pages somewhere nobody "
             "reads is worse than failing.",
        default=str(_HOME / "ScribeJay"),
    ),
    Setting(
        key="CORRESPONDENCE_DIR", section="output", name="correspondence_dir", type="path",
        label="Correspondence folder",
        help="Where the daily sent-mail page is written. Kept out of the "
             "journal folder on purpose so it is not swept into an ingest queue.",
        default=str(_HOME / "ScribeJay" / "correspondence"),
    ),
    Setting(
        key="BRIEF_TO_EMAIL", section="output", name="fallback_email",
        label="Fallback email address",
        help="If writing to the journal folder fails, the draft is emailed "
             "here instead so a day's work is never lost. Needs Google set up.",
        default=None,
    ),

    # ---- model routing ------------------------------------------------------
    # No default on purpose, unlike every other row here. core/model.py treats
    # unset as "no opinion" and logs `from unset` — which is how a run says out
    # loud that nobody chose a backend, the failure mode docs/llm-backend.md
    # exists to make visible. A schema default of "ollama" would resolve to the
    # same model while reporting that someone had picked it. The effective
    # fallback lives in model._resolve_backend, and stays there.
    Setting(
        key="SCRIBEJAY_LLM_BACKEND", section="model", name="backend", type="choice",
        label="Model backend", choices=("ollama", "gemini", "openrouter"),
        help="Which model writes the summaries. Unset means local Ollama: free, "
             "and nothing leaves the machine. Both cloud backends are billed "
             "per token by the provider — 'gemini' sends that task's gathered "
             "input to Google, 'openrouter' sends it to OpenRouter and on to "
             "whichever model you pick there. Overridable per task under "
             "[model.per_task].",
        default=None,
    ),
    Setting(
        key="OLLAMA_HOST", section="model", name="ollama_host",
        label="Ollama host", help="Base URL of the local Ollama server.",
        default="http://localhost:11434",
    ),
    Setting(
        key="OLLAMA_MODEL", section="model", name="ollama_model",
        label="Ollama model", help="Model tag to run, e.g. gemma4.",
        default="gemma4",
    ),
    Setting(
        key="OLLAMA_NUM_CTX", section="model", name="ollama_num_ctx", type="int",
        label="Context window (tokens)",
        help="How much input the model accepts in one call.",
        default="8192",
    ),
    Setting(
        key="OLLAMA_NUM_PREDICT", section="model", name="ollama_num_predict", type="int",
        label="Output budget (tokens)",
        help="Ceiling on one reply. Thinking tokens share this budget, which "
             "is why template-filling calls pass think=False.",
        default="3072",
    ),
    Setting(
        key="OLLAMA_TIMEOUT", section="model", name="ollama_timeout", type="float",
        label="Model timeout (seconds)", help="Per-call timeout for a completion.",
        default="300",
    ),
    Setting(
        key="OLLAMA_WARM_TIMEOUT", section="model", name="ollama_warm_timeout", type="float",
        label="Warm-up timeout (seconds)",
        help="Longer than the call timeout because a cold model has to be "
             "read off disk first.",
        default="600",
    ),
    Setting(
        key="OLLAMA_KEEP_ALIVE", section="model", name="ollama_keep_alive",
        label="Keep model loaded for",
        help="How long Ollama holds the model in memory after a call, e.g. 30m.",
        default="30m",
    ),
    Setting(
        key="SCRIBEJAY_GEMINI_MODEL", section="model", name="gemini_model",
        label="Gemini model", help="Used only when the backend is 'gemini'.",
        default="gemini-3.8-flash",
    ),
    Setting(
        key="SCRIBEJAY_GEMINI_MAX_OUTPUT_TOKENS", section="model",
        name="gemini_max_output_tokens", type="int",
        label="Gemini output budget (tokens)", help="Ceiling on one Gemini reply.",
        default="8192",
    ),
    Setting(
        key="SCRIBEJAY_GEMINI_THINKING_BUDGET", section="model",
        name="gemini_thinking_budget", type="int",
        label="Gemini 2.x thinking budget (tokens)",
        help="Only sent to gemini-2.x models; later models use the thinking "
             "level below. Thinking shares the output budget, so a large "
             "value here can empty a template-filling reply. 0 disables "
             "thinking; 128 is the portable floor for a model that refuses "
             "to turn it off.",
        default="0",
    ),
    Setting(
        key="SCRIBEJAY_GEMINI_THINKING_LEVEL", section="model",
        name="gemini_thinking_level", type="choice",
        label="Gemini thinking level",
        help="Sent to every model after gemini-2.x, which reject a token "
             "budget. Thinking shares the output budget, so keep it low for "
             "template-filling work. Supported levels vary by model: "
             "gemini-3.8-flash rejects minimal with a 400.",
        choices=("minimal", "low", "medium", "high"),
        default="low",
    ),
    Setting(
        key="GEMINI_API_KEY", section="model", name="gemini_api_key", secret=True,
        label="Gemini API key",
        help="Only needed if you pick the 'gemini' backend. From "
             "https://aistudio.google.com/apikey.",
    ),
    Setting(
        key="OPENROUTER_MODEL", section="model", name="openrouter_model",
        label="OpenRouter model",
        help="Used only when the backend is 'openrouter'. A slug from "
             "https://openrouter.ai/models, e.g. anthropic/claude-sonnet-5.6 "
             "(the default, and a paid frontier model), or an @preset/ slug. "
             "The models page prices every slug; a ':free' one costs nothing.",
        default="anthropic/claude-sonnet-5.6",
    ),
    Setting(
        key="OPENROUTER_MAX_OUTPUT_TOKENS", section="model",
        name="openrouter_max_output_tokens", type="int",
        label="OpenRouter output budget (tokens)",
        help="Ceiling on one OpenRouter reply. On a reasoning model the "
             "reasoning is billed and can be drawn from this budget, which is "
             "why template-filling calls pass think=False.",
        default="8192",
    ),
    Setting(
        key="OPENROUTER_API_KEY", section="model", name="openrouter_api_key",
        secret=True, label="OpenRouter API key",
        help="Only needed if you pick the 'openrouter' backend. From "
             "https://openrouter.ai/keys. Every run on this backend spends "
             "credit on that key.",
    ),

    # ---- google -------------------------------------------------------------
    Setting(
        key="GOOGLE_CREDENTIALS_PATH", section="google", name="credentials_path",
        type="path", feature="google",
        label="OAuth client file",
        help="The client-secret JSON downloaded from Google Cloud Console. "
             "A relative path is resolved against a source checkout if the "
             "file is there, and against ~/.scribejay otherwise.",
        default_under_config_home="google_credentials.json",
    ),
    Setting(
        key="GOOGLE_TOKEN_PATH", section="google", name="token_path",
        type="path", feature="google",
        label="OAuth token cache",
        help="Where the token is stored after the one-time browser consent. "
             "Written by Google's own library, so it is not a Keychain item.",
        default_under_config_home="google_token.json",
    ),
    Setting(
        key="GOOGLE_CALENDAR_ID", section="google", name="calendar_id", feature="google",
        label="Calendar", help="Which calendar to read and write. 'primary' is yours.",
        default="primary",
    ),
    Setting(
        key="GOOGLE_HTTP_TIMEOUT_S", section="google", name="http_timeout_s",
        type="int", feature="google",
        label="Google API timeout (seconds)",
        help="Without this the Google client has no timeout at all, and a "
             "stalled call could run past the next scheduled start.",
        default="30",
    ),
    Setting(
        key="GOOGLE_OAUTH_PORT", section="google", name="oauth_port",
        type="int", feature="google",
        label="Consent callback port",
        help="Local port the browser redirects to during the one-time "
             "consent. 0 picks any free port, which is right unless you "
             "registered a fixed redirect URI.",
        default="0",
    ),

    # ---- chrome -------------------------------------------------------------
    # Chrome's history database path is not configurable today: chrome.py reads
    # the standard profile location. It needs no permission (measured — see
    # cli/doctor.py); the wizard and doctor check that it opens.
    #
    # The rows below configure web fetch: reading a few of the day's pages so
    # the review can say what they said rather than guessing from a url. Not a
    # feature in core/features.py, deliberately — a feature is a source a user
    # declines, and this enriches a source they already have.
    Setting(
        key="SCRIBEJAY_WEB_FETCH_ENABLED", section="chrome", name="web_fetch",
        type="bool", feature="chrome",
        label="Read the pages, not just the links",
        help="Off by default. When on, the daily Chrome review fetches a few "
             "of yesterday's pages from this Mac and summarises them locally, "
             "so bullets describe what a page said instead of inferring it "
             "from the address. See docs/web-fetch.md.",
        default="0",
    ),
    Setting(
        key="SCRIBEJAY_WEB_FETCH_MAX_PAGES", section="chrome",
        name="web_fetch_max_pages", type="int", feature="chrome",
        label="Pages to read per day",
        help="How many of the day's pages to fetch. Each one costs a local "
             "model call. 1 to 20; anything else falls back to 5.",
        default="5",
    ),
    Setting(
        key="SCRIBEJAY_WEB_FETCH_TIMEOUT", section="chrome",
        name="web_fetch_timeout", type="float", feature="chrome",
        label="Page fetch timeout (seconds)",
        help="Per-page ceiling. The whole job runs at 4:15 AM, so this times "
             "the page count is the worst case it can add to the run.",
        default="20",
    ),
    # ---- transcripts --------------------------------------------------------
    Setting(
        key="CLAUDE_CONFIG_DIR", section="transcripts", name="claude_dir",
        type="path", feature="transcripts",
        label="Claude Code folder",
        help="Where Claude Code keeps its session transcripts.",
        default=str(_HOME / ".claude"),
    ),
    Setting(
        key="CODEX_HOME", section="transcripts", name="codex_dir",
        type="path", feature="transcripts",
        label="Codex folder",
        help="Where Codex keeps its session transcripts.",
        default=str(_HOME / ".codex"),
    ),
    Setting(
        key="SCRIBEJAY_GEMINI_CHATS_DIR", section="transcripts", name="gemini_chats_dir",
        type="path", feature="transcripts",
        label="Gemini chat drop folder",
        help="The Gemini website keeps no chats on this Mac, so exported "
             "chats are read from a folder you drop them into. Antigravity "
             "chats are found without this.",
        default=str(_HOME / "ScribeJay" / "gemini_inbox"),
    ),
    # Deliberately not type="path": this value is a path *pattern* that gets
    # compared against a folder name, never a folder ScribeJay opens, so it
    # must not have to exist on disk before the settings screen will save it.
    Setting(
        key="SCRIBEJAY_EXCLUDED_SESSIONS_DIR", section="transcripts",
        name="excluded_sessions_dir",
        feature="transcripts",
        label="Ignore sessions under",
        help="Sessions whose working directory is inside this folder are "
             "skipped — the throwaway worktrees a headless agent builds in, "
             "which are a machine's work rather than yours.",
        default=str(_HOME / "Projects" / ".wren-builds"),
    ),
    Setting(
        key="AI_CHAT_LEARNINGS_MAX_CHARS", section="transcripts", name="max_chars",
        type="int", feature="transcripts",
        label="Transcript input cap (characters)",
        help="How much conversation text is compacted into one prompt. "
             "Bounds the prompt so a long day cannot overflow the context.",
        default="12000",
    ),
    Setting(
        key="SCRIBEJAY_SESSION_BLOCK_GAP_MINUTES", section="transcripts", name="block_gap_minutes",
        type="int", feature="transcripts",
        label="Session gap (minutes)",
        help="A pause longer than this splits one coding session into two "
             "calendar blocks.",
        default="20",
    ),
    Setting(
        key="SCRIBEJAY_SESSION_BLOCK_MIN_MINUTES", section="transcripts", name="block_min_minutes",
        type="int", feature="transcripts",
        label="Shortest session (minutes)",
        help="Sessions shorter than this are dropped rather than logged.",
        default="10",
    ),
    Setting(
        key="SCRIBEJAY_SESSION_BLOCK_MAX_CHARS", section="transcripts", name="block_max_chars",
        type="int", feature="transcripts",
        label="Session summary input cap (characters)",
        help="How much of a session is shown to the model when it writes the "
             "block's one-line description.",
        default="6000",
    ),

    # ---- git ----------------------------------------------------------------
    Setting(
        key="PROJECTS_DIR", section="git", name="projects_dir",
        type="path", feature="git",
        label="Projects folder",
        help="Every git checkout directly under this folder is scanned for "
             "yesterday's commits.",
        default=str(_HOME / "Projects"),
    ),
    Setting(
        key="SCRIBEJAY_GIT_AUTHOR", section="git", name="author", feature="git",
        label="Your git author name",
        help="Only commits by this author are counted, so a shared repo does "
             "not fill your journal with someone else's work. Leave empty to "
             "use the machine's git config.",
        default=None,
    ),

    # ---- strava -------------------------------------------------------------
    # All three are secrets: they are one credential set, they are entered
    # together, and the client id is only meaningful next to the secret.
    Setting(
        key="STRAVA_CLIENT_ID", section="strava", name="client_id",
        secret=True, feature="strava",
        label="Strava client ID",
        help="From https://www.strava.com/settings/api, after creating an app.",
    ),
    Setting(
        key="STRAVA_CLIENT_SECRET", section="strava", name="client_secret",
        secret=True, feature="strava",
        label="Strava client secret", help="From the same Strava API settings page.",
    ),
    Setting(
        key="STRAVA_REFRESH_TOKEN", section="strava", name="refresh_token",
        secret=True, feature="strava",
        label="Strava refresh token",
        help="Minted once by `python -m scribejay.sources.strava --authorize`, "
             "which needs the client ID and secret above to be set first.",
    ),

    # ---- clickup ------------------------------------------------------------
    Setting(
        key="CLICKUP_API_TOKEN", section="clickup", name="api_token",
        secret=True, feature="clickup",
        label="ClickUp API token",
        help="A personal token from ClickUp Settings -> Apps. Used to record "
             "work that closes a task but leaves no commit behind.",
    ),

    # ---- notify -------------------------------------------------------------
    Setting(
        key="NTFY_URL", section="notify", name="url", feature="notify",
        label="ntfy topic URL",
        help="Where a failed run pushes an alert, e.g. "
             "https://ntfy.sh/your-private-topic. Leave empty to run with "
             "push off — an unset URL is 'switched off', not 'delivery failed'.",
        default=None,
    ),
    Setting(
        key="NTFY_TOKEN", section="notify", name="token",
        secret=True, feature="notify",
        label="ntfy access token", help="Only needed for a protected topic.",
    ),

    # ---- feature toggles ----------------------------------------------------
    # No defaults, on purpose. An unanswered toggle is not "off" — it means the
    # user has not said, and scribejay/core/features.py answers by asking the
    # machine whether the feature is even set up. That one rule serves a fresh
    # install (nothing configured, everything quiet) and a long-running one
    # (credentials present, nothing changes) without asking either of them a
    # question. A default here would collapse "not said" into "no" and take
    # that away.
    Setting(
        key="SCRIBEJAY_FEATURE_CHROME", section="features", name="chrome",
        type="bool", feature="chrome", default=None,
        label="Read Chrome browsing history",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_TRANSCRIPTS", section="features", name="transcripts",
        type="bool", feature="transcripts", default=None,
        label="Read Claude Code, Codex, Antigravity and Gemini chat sessions",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_GIT", section="features", name="git",
        type="bool", feature="git", default=None,
        label="Read commits from your projects folder",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_GOOGLE_CALENDAR", section="features", name="google_calendar",
        type="bool", feature="google", default=None,
        label="Read and colour your Google Calendar",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_GMAIL", section="features", name="gmail",
        type="bool", feature="google", default=None,
        label="Read who you emailed, and who emailed you",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_YOUTUBE", section="features", name="youtube",
        type="bool", feature="google", default=None,
        label="Read your YouTube Likes",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_STRAVA", section="features", name="strava",
        type="bool", feature="strava", default=None,
        label="Log Strava activities onto the calendar",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_CLICKUP", section="features", name="clickup",
        type="bool", feature="clickup", default=None,
        label="Include ClickUp tasks you closed",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
    Setting(
        key="SCRIBEJAY_FEATURE_NOTIFY", section="features", name="notify",
        type="bool", feature="notify", default=None,
        label="Push an alert when a run fails",
        help="Leave unanswered to let ScribeJay decide from whether this is "
             "set up. Answer to override that guess in either direction.",
    ),
)


# ---- structured defaults ---------------------------------------------------
# `persona`, `calendar` and `learnings` are settings too, but they are not flat
# scalars: a list of eleven calendar categories is not "the string an
# environment variable would carry", which is what `Setting.default` is
# documented to hold. So they get a table of their own rather than a `Setting`
# row with a JSON blob stuffed into it.
#
# These are the shipped defaults, and until Phase 6 they lived in a committed
# `preferences.example.json` that had to be found on disk at import. Several
# modules build a module-level constant from this data *at import*
# (`sinks/calendar.py:CATEGORY_COLORS`, `calendar_colorizer.py:VALID_COLOR_IDS`),
# so an install that could not find that file got an empty constant and a
# broken process rather than one failed call. Here there is no file to find.
#
# `config.section()` layers the user's own `~/.scribejay/config.json` section on
# top of nothing — a section the user has written REPLACES the default whole
# rather than merging key by key, because a user who edits their category list
# down to four means four, not four plus the eleven shipped ones.
# Google Calendar's own event palette: the eleven colorIds a calendar event can
# carry, and nothing else. Google's, not ScribeJay's — an event coloured "12"
# is rejected by the API, so this doubles as the validation list for the
# settings screen. The hex values are cosmetic, used only to draw a swatch next
# to each name; the `color_id` is what actually reaches Google.
GOOGLE_EVENT_COLORS: tuple[tuple[str, str, str], ...] = (
    ("1", "Lavender", "#7986CB"),
    ("2", "Sage", "#33B679"),
    ("3", "Grape", "#8E24AA"),
    ("4", "Flamingo", "#E67C73"),
    ("5", "Banana", "#F6BF26"),
    ("6", "Tangerine", "#F4511E"),
    ("7", "Peacock", "#039BE5"),
    ("8", "Graphite", "#616161"),
    ("9", "Blueberry", "#3F51B5"),
    ("10", "Basil", "#0B8043"),
    ("11", "Tomato", "#D50000"),
)

COLOR_NAMES: dict[str, str] = {cid: name for cid, name, _ in GOOGLE_EVENT_COLORS}
COLOR_HEX: dict[str, str] = {cid: hexv for cid, _, hexv in GOOGLE_EVENT_COLORS}


STRUCTURED_DEFAULTS: dict[str, dict] = {
    "persona": {
        "user_name": "Alex",
    },
    "calendar": {
        # `role` is how operational code finds a category without knowing the
        # personal name a user gave it — rename "Work" to "Day job" and the
        # lookups still resolve. `hint` is extra wording handed to the model
        # when it classifies an event.
        "categories": [
            {"name": "Work", "color_id": "1", "color_name": "Lavender",
             "role": "work"},
            {"name": "Volunteering", "color_id": "9", "color_name": "Blueberry"},
            {"name": "Fitness", "color_id": "4", "color_name": "Flamingo",
             "role": "fitness"},
            {"name": "Meal Prep", "color_id": "10", "color_name": "Basil"},
            {"name": "Domestic/Chores", "color_id": "5", "color_name": "Banana"},
            {"name": "Meetings", "color_id": "3", "color_name": "Grape",
             "hint": "with others", "role": "meetings"},
            {"name": "Travel", "color_id": "7", "color_name": "Peacock",
             "hint": "/ Vacation"},
            {"name": "Dining Out", "color_id": "7", "color_name": "Peacock",
             "hint": "(dinner reservations, date nights — not a working lunch "
                     "or coffee, which are Meetings)"},
            {"name": "Shows/Events", "color_id": "7", "color_name": "Peacock",
             "hint": "(concerts, theater, sporting events)"},
            {"name": "Appointments", "color_id": "6", "color_name": "Tangerine",
             "hint": "(doctor, dentist, car, etc.)", "role": "appointments"},
            {"name": "Uncategorized", "color_id": "11", "color_name": "Tomato",
             "hint": "(only if genuinely unable to tell)", "role": "fallback"},
        ],
    },
    "learnings": {
        # What the daily reviews ignore. `excluded_domains` matches a domain
        # and its subdomains, so "sharepoint.com" covers "tenant.sharepoint.com".
        # `excluded_keywords` are case-insensitive substrings matched against
        # calendar summaries, browsed-page titles, and page paths.
        "excluded_keywords": [],
        "excluded_domains": [
            "sharepoint.com",
            "office.com",
            "office365.com",
            "outlook.live.com",
            "onedrive.live.com",
            "teams.microsoft.com",
            "microsoftonline.com",
            "cloud.microsoft",
        ],
    },
}

# The sections above, in the order the wizard should walk them. `core/config.py`
# imports this rather than keeping its own copy, so a fourth structured section
# is one edit here.
PREFERENCE_SECTIONS: tuple[str, ...] = tuple(STRUCTURED_DEFAULTS)


BY_KEY: dict[str, Setting] = {s.key: s for s in SETTINGS}

# GOOGLE_API_KEY is read as an alias for GEMINI_API_KEY by the Gemini backend.
# It gets no row of its own — two rows for one value would give the settings
# screen two fields that silently shadow each other — but it is a legitimate
# secret name, so the Keychain and the migration must both recognise it.
SECRET_ALIASES: dict[str, str] = {"GOOGLE_API_KEY": "GEMINI_API_KEY"}

SECRET_KEYS: frozenset[str] = frozenset(
    [s.key for s in SETTINGS if s.secret] + list(SECRET_ALIASES)
)


def get(key: str) -> Setting | None:
    return BY_KEY.get(key)


def default_for(key: str) -> str | None:
    """The shipped default for `key`, with a config-home default joined now
    rather than at import. The single reader of `Setting.default`: reaching
    past this for the raw field gets a None for the three rows that use
    `default_under_config_home`."""
    setting = BY_KEY.get(key)
    if setting is None:
        return None
    if setting.default_under_config_home is not None:
        return str(config_home() / setting.default_under_config_home)
    return setting.default


def is_secret(key: str) -> bool:
    return key in SECRET_KEYS


def by_feature(feature: str) -> list[Setting]:
    """Every setting belonging to one feature, in declaration order — the
    order the wizard asks its questions and the settings screen draws its
    groups."""
    return [s for s in SETTINGS if s.feature == feature]


def sections() -> list[str]:
    """Settings-file section names in declaration order, de-duplicated."""
    seen: list[str] = []
    for s in SETTINGS:
        if not s.secret and s.section not in seen:
            seen.append(s.section)
    return seen


def structured_default(name: str) -> dict:
    """A deep copy of one shipped preference section.

    A copy, not the table itself: callers merge, sort and prune what they get
    back, and a caller that mutated the module-level default would change what
    every later reader in the same process sees."""
    return copy.deepcopy(STRUCTURED_DEFAULTS.get(name, {}))
