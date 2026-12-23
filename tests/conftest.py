"""Shared pytest fixtures.

ScribeJay owns no dashboard, no web app and no daemon threads, so it needs no
fixture guarding any of those. What it DOES have is production state that a
test can reach and damage, and every one of those channels is guarded here
suite-wide rather than per-test — a missed convention has to stay harmless:

- Every task calls `setup_logger`, which writes to the real `logs/` dir if
  left alone. Redirected below, with a hard-block backstop: a missed redirect
  fails loudly (in the test that caused it) instead of quietly appending
  fixture rows into the user's real logs.
- Every learnings/correspondence task writes into the user's real journal and
  correspondence folders (LEARNINGS_DIR, CORRESPONDENCE_DIR) unless
  redirected.
- `notify_failure` POSTs to the real ntfy server and falls back to a real
  Gmail send on a failure path every task's tests exercise on purpose.
  Both egress channels are stubbed suite-wide.
- `ai_chat_learnings` has its own dedup store (STATE_PATH) and reads real
  `~/.claude` / `~/.codex` / `~/.gemini` / Gemini-drop-folder paths off disk.
- `correspondence.py` keeps a thread store under `~/.scribejay`, carrying who
  he has ever written to and when. A test that reached it would poison the
  continuity notes on his real pages — "first contact" is a claim about that
  file. Redirected below.
- `sources/gmail.py` reads the user's real mailbox. Both fetchers degrade to
  {"error": ...} on failure, so a test that reached Gmail would still pass —
  the block below raises a BaseException instead, which that degrade path
  cannot swallow.
- `core/google.py` builds every Google client, for the calendar reader and
  both calendar writes as well as Gmail and YouTube. `get_credentials()` is
  the choke point under all of them: it reads and rewrites the user's real
  OAuth token file and can open a consent server in their browser. Every
  caller degrades on `Exception`, so this guard raises a BaseException too.
- `core/usage_ledger.py` appends a row to logs/usage.jsonl on every model
  call, and drops a .lock sidecar beside it. Redirected below.
- ClickUp and Gemini are both live network egress the suite must never reach.
- `sources/web_fetch.py` fetches arbitrary web pages the developer actually
  visited. The fetch is stubbed suite-wide, and its on-disk cache is
  redirected so a test cannot read or poison the real one.
- `core/config.py` reads the user's real ~/.scribejay/config.json AND their
  real config/.env at import — and the .env is the top resolution layer, so
  it silently decides every setting the suite sees. `core/secrets.py` reads
  and writes their real login Keychain. All three are production state; all
  three are redirected or stubbed below.
- `scribejay schedule install` writes plists into the user's real
  ~/Library/LaunchAgents and runs `launchctl bootstrap` on them. That is the
  user's actual schedule; a test that reached it could unload their jobs.
  Both the directory and the launchctl subprocess are redirected below.
- `scribejay settings` binds a socket and opens a browser. Neither happens in
  a test: `serve()` is never called, and `webbrowser.open` is stubbed so a
  missed one cannot pop a window on the developer's screen mid-suite.
- `daily_commits` reads the machine: `sources/git.py` walks PROJECTS_DIR
  (defaulting to the developer's real ~/Projects) and shells out to git for
  every checkout there — including `fetch_repos()`, which runs `git fetch
  --all`. That is network egress AND a write into real repositories, so
  PROJECTS_DIR is pinned to a tmp_path for the whole suite.
"""

import logging
import os
import tempfile
from pathlib import Path

import pytest

# BEFORE any scribejay import: scribejay/core/config.py resolves its settings
# path and loads the file at import time, so a redirect installed after the
# import below would already have missed. Without this, every test in the
# suite reads the developer's own ~/.scribejay/config.json — their real
# timezone, model, and folder paths — and a fresh clone and a configured
# machine would disagree about what the suite proves.
_TEST_CONFIG_DIR = Path(tempfile.mkdtemp(prefix="scribejay-test-config-"))
os.environ["SCRIBEJAY_CONFIG_DIR"] = str(_TEST_CONFIG_DIR)

# Same reasoning for the legacy config/.env. It is folded into os.environ at
# config import, and os.environ is the TOP resolution layer — so without this
# every test resolves settings through whatever the developer happens to have
# configured (their model tag, their calendar, their timezone), and a fresh
# clone and a working machine disagree about what a green suite proves. Pointed
# at a path inside the throwaway dir, which deliberately does not exist.
os.environ["SCRIBEJAY_ENV_FILE"] = str(_TEST_CONFIG_DIR / "absent.env")

from scribejay.core import config as _config  # noqa: E402
from scribejay.core import features as _features  # noqa: E402
from scribejay.core import google as _google  # noqa: E402
from scribejay.core import logs as _logs  # noqa: E402
from scribejay.core import usage_ledger as _usage_ledger  # noqa: E402
from scribejay.core import secrets as _secrets  # noqa: E402
from scribejay.core import notify as _notify  # noqa: E402
from scribejay.core.backends import gemini as _gemini_backend  # noqa: E402
from scribejay.core.backends import openrouter as _openrouter_backend  # noqa: E402
from scribejay.sinks import email as _email  # noqa: E402
from scribejay.sources import chrome as _chrome  # noqa: E402
from scribejay.sources import clickup as _clickup  # noqa: E402
from scribejay.sources import gmail as _gmail  # noqa: E402
from scribejay.sources import transcripts as _chat_transcripts  # noqa: E402
from scribejay.sources import web_fetch as _web_fetch  # noqa: E402
from scribejay import ai_chat_learnings as _ai_chat_learnings  # noqa: E402
from scribejay import correspondence as _correspondence  # noqa: E402
from scribejay import daily_youtube_learnings as _daily_youtube_learnings  # noqa: E402
from scribejay.cli import schedule as _schedule  # noqa: E402
from scribejay.cli import settings_server as _settings_server  # noqa: E402

# Resolved from the source tree rather than from any redirect, so it still names
# the real directory when a redirect is the thing that's broken.
_REAL_LOGS_DIR = Path(_logs.__file__).resolve().parent.parent.parent / "logs"

# Both lines run at conftest import — before any test module runs. The env var
# covers a child interpreter, should one ever be spawned; the attribute covers
# this process.
_TEST_LOGS_DIR = Path(tempfile.mkdtemp(prefix="scribejay-test-logs-"))
os.environ["SCRIBEJAY_LOGS_DIR"] = str(_TEST_LOGS_DIR)
_logs.LOGS_DIR = _TEST_LOGS_DIR
# Same treatment for the usage ledger, which lives in the same directory and is
# written on every model call. It binds LEDGER_PATH at import, and the imports
# above run before the env var line, so setting the env alone would be too
# late: the module already resolved the real logs/ dir.
_usage_ledger.LOGS_DIR = _TEST_LOGS_DIR
_usage_ledger.LEDGER_PATH = _TEST_LOGS_DIR / "usage.jsonl"


def _forbid_production_log_handlers() -> None:
    """Make a log handler on the real logs/ raise instead of quietly appending.

    The backstop behind the redirect above: that moves the path, this refuses
    the write. Patched onto FileHandler, which RotatingFileHandler — what
    setup_logger actually builds — constructs through. Installed at import,
    permanently and process-wide, so a missed redirect fails in the test that
    caused it rather than being discovered in the log later.
    """
    original_init = logging.FileHandler.__init__

    def _guarded_init(self, filename, *args, **kwargs):
        if Path(filename).resolve().parent == _REAL_LOGS_DIR:
            raise RuntimeError(
                f"a test tried to open the production log {filename} — the logs/ "
                "redirect in tests/conftest.py is not in effect for whatever built "
                "this handler."
            )
        return original_init(self, filename, *args, **kwargs)

    logging.FileHandler.__init__ = _guarded_init


_forbid_production_log_handlers()


@pytest.fixture(autouse=True)
def _isolate_task_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(_logs, "LOGS_DIR", tmp_path)
    # The setattr covers core/logs.py, which resolved the directory once at
    # import. Anything resolving it *per call* — scribejay/cli/doctor.py reads
    # the last run out of these files, and writes a probe file to check the
    # folder is writable — needs the setting itself redirected, or it lands in
    # the developer's real logs/ folder.
    #
    # It also covers the one writer here that is not a log handler, and so is
    # invisible to the FileHandler guard above: setup_logger trims
    # <task>.launchd.log in place, through this same LOGS_DIR.
    monkeypatch.setenv("SCRIBEJAY_LOGS_DIR", str(tmp_path))
    # Both attributes, because record() reads LEDGER_PATH and _prune_if_large
    # is handed that same path.
    monkeypatch.setattr(_usage_ledger, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(_usage_ledger, "LEDGER_PATH", tmp_path / "usage.jsonl")


@pytest.fixture(autouse=True)
def _isolate_vault_dirs(tmp_path, monkeypatch):
    # scribejay.sinks.vault._learnings_dir() reads this env at call time.
    monkeypatch.setenv("LEARNINGS_DIR", str(tmp_path))
    # scribejay.correspondence._correspondence_dir() reads this env at call
    # time — a second real vault path, deliberately kept out of the ingest
    # queue, and it gets the same backstop.
    monkeypatch.setenv("CORRESPONDENCE_DIR", str(tmp_path))


class _GmailEgress(BaseException):
    """Deliberately NOT an Exception. `sources/gmail.py` ends its fetchers in
    `except Exception: return {"error": ...}` (degrade-don't-crash), so an
    ordinary error raised by this guard would be caught by the very code it
    guards and returned as a tidy error dict — the test would pass having
    proved nothing, and a real run would still have gone to the network."""


@pytest.fixture(autouse=True)
def _block_gmail_egress(monkeypatch):
    """Stub the one client choke point in sources/gmail.py.

    Added when the module grew a second fetcher. Until then `daily_correspondence`
    stubbed the single function it called and that was enough — which is exactly
    the fragility AGENTS.md warns about: the day a second entry point appeared,
    every test of that task started reaching for the user's real mailbox and
    still passed, because the fetcher degrades on failure. Per-test stubbing is
    the convention; this is the backstop that makes missing one loud."""
    def _blocked(*a, **k):
        raise _GmailEgress(
            "a test reached the live Gmail API — stub the caller's fetch "
            "function, or scribejay.sources.gmail._service, in that test.")
    monkeypatch.setattr(_gmail, "_service", _blocked)


class _GoogleEgress(BaseException):
    """Deliberately NOT an Exception, for the same reason _GmailEgress is not.
    Every caller of build_service() — both calendar writes, the calendar
    reader, YouTube, Gmail — ends in `except Exception: return {"error": ...}`,
    so an ordinary error raised here would be caught by the very code it
    guards: the test would pass having proved nothing."""


@pytest.fixture(autouse=True)
def _block_google_egress(monkeypatch):
    """Stub the one credential choke point in core/google.py.

    Guarded at `get_credentials` rather than at `build_service`, because every
    consumer does `from scribejay.core.google import build_service` — a name
    bound in that module at import, so patching core.google.build_service
    would miss all of them and a hand-kept list of consumer modules would go
    stale the day a seventh one appears. build_service() looks `get_credentials`
    up in core/google.py's own globals on every call, so one patch covers each
    consumer however it imported.

    What it protects is not only the network: get_credentials() reads, refreshes
    and rewrites the user's real OAuth token file, and on a miss runs
    InstalledAppFlow, which opens a browser and binds a local consent server.
    tests/test_google.py re-patches this per test to exercise the real code, and
    the calendar/youtube tests stub their own module's build_service."""
    def _blocked(*a, **k):
        raise _GoogleEgress(
            "a test reached the real Google credentials — stub the caller's "
            "own build_service, or scribejay.core.google.get_credentials, in "
            "that test.")

    monkeypatch.setattr(_google, "get_credentials", _blocked)
    # A service cached by an earlier test would be returned before
    # get_credentials is ever consulted, so the guard would not fire.
    _google._SERVICES.clear()


@pytest.fixture(autouse=True)
def _isolate_correspondence_store(tmp_path, monkeypatch):
    """Redirect the correspondence thread store off the real one.

    Patched on the function rather than through the config redirect, the way
    web_fetch's cache is: `config.resolve_path` gives a bare filename to the
    *checkout* when the file happens to exist there, so a test that wrote one
    into the repo root would silently bind every later run to it.

    The store is what the continuity notes are computed from, so a test row
    landing in it would make a real page say "first contact" about somebody he
    has known for a year. tests/test_correspondence.py re-patches per test."""
    monkeypatch.setattr(_correspondence, "store_path",
                        lambda: tmp_path / "correspondence_threads.json")


@pytest.fixture(autouse=True)
def _isolate_youtube_learnings_store(tmp_path, monkeypatch):
    """Redirect the YouTube catch-up marker off the real one, patched on the
    function for the same reason as the correspondence store above. A test
    date landing in the real marker would make the 4:05 job skip real days."""
    monkeypatch.setattr(_daily_youtube_learnings, "state_path",
                        lambda: tmp_path / "youtube_learnings_state.json")


@pytest.fixture(autouse=True)
def _isolate_ai_chat_learnings(tmp_path, monkeypatch):
    # Redirect the Gemini-dedup store to tmp, and point all chat sources away
    # from the user's real data: no test may read ~/.claude, ~/.codex or ~/.gemini session
    # transcripts or the real Gemini drop folder, and none may write the
    # production state store.
    monkeypatch.setattr(_ai_chat_learnings, "STATE_PATH",
                        tmp_path / "ai_chat_learnings_state.json")
    monkeypatch.setattr(_chat_transcripts, "CLAUDE_PROJECTS_DIR", tmp_path / "claude_projects")
    monkeypatch.setattr(_chat_transcripts, "CODEX_SESSIONS_DIR", tmp_path / "codex_sessions")
    monkeypatch.setattr(_chat_transcripts, "ANTIGRAVITY_DIRS",
                        (tmp_path / "antigravity", tmp_path / "antigravity-ide"))
    # The constants above are fixed at import. claude_projects_dir() and
    # codex_sessions_dir() re-read these settings on every call, and
    # features.configured("transcripts") calls them, so redirect those too.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude_home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex_home"))
    monkeypatch.setenv("SCRIBEJAY_GEMINI_CHATS_DIR", str(tmp_path / "gemini_inbox"))


class _HttpEgress(BaseException):
    """An unstubbed Strava or Ollama request. Not an Exception, for the same
    reason as _ClickUpEgress below."""


class _StubNtfyResponse:
    def raise_for_status(self):
        pass

    def json(self):
        return {"healthy": True}


@pytest.fixture(autouse=True)
def _isolate_chrome_history(tmp_path, monkeypatch):
    """Point Chrome's History file at a path that does not exist. The real
    one is the developer's browsing; features.configured("chrome") stats it
    and fetch_chrome_history opens it. Tests that need one set their own."""
    monkeypatch.setattr(_chrome, "HISTORY_PATH", tmp_path / "chrome_history")


@pytest.fixture(autouse=True)
def _block_ntfy_egress(monkeypatch):
    """Stub both verbs the ntfy module speaks — post (publish) and get (health).
    notify_failure fires a real push at the user's phone on every task-failure
    path a test exercises; test_notify.py re-patches both per-test to exercise
    the real code."""
    #
    # `_notify.requests` is the one shared requests module, so this stub also
    # answers every other module's requests.post/get. Strava and Ollama calls
    # would get a fake ntfy reply and a test would pass on it, so those two
    # raise instead (BaseException: both callers catch Exception).
    def _stub(url, *a, **k):
        ollama = _config.getenv("OLLAMA_HOST") or "http://localhost:11434"
        if "strava.com" in str(url) or str(url).startswith(ollama):
            raise _HttpEgress(f"a test reached {url} — stub the caller")
        return _StubNtfyResponse()
    monkeypatch.setattr(_notify.requests, "post", _stub)
    monkeypatch.setattr(_notify.requests, "get", _stub)


@pytest.fixture(autouse=True)
def _block_email_send(monkeypatch):
    # persist_or_email's fallback and calendar_colorizer's failure notice both
    # send a real Gmail message when left unstubbed, which put an egress path
    # behind failure branches tests exercise on purpose.
    def _no_real_email(*a, **k):
        raise RuntimeError("real Gmail send blocked in tests — stub send_email")
    monkeypatch.setattr(_email, "send_email", _no_real_email)


class _ClickUpEgress(BaseException):
    """Deliberately NOT an Exception. closed_tasks() ends in
    `except Exception: return http_error(e)` (degrade-don't-crash), so an
    ordinary error raised by the guard below would be caught by the very code
    it is guarding and returned as a tidy {"error": ...} — the test would pass
    having proved nothing, and a real run would still have gone to the network.
    Inheriting from BaseException is what makes the guard reach the test
    runner."""


@pytest.fixture(autouse=True)
def _block_clickup_egress(monkeypatch):
    """Every ClickUp call reaches api.clickup.com with the user's REAL personal
    token, because _client() loads config/.env at call time. Loud on purpose —
    the message names the fix. test_clickup.py re-patches this per test."""
    def _blocked(*a, **k):
        raise _ClickUpEgress(
            "a test reached the live ClickUp API. Stub the caller's clickup "
            "function or clickup._get."
        )
    monkeypatch.setattr(_clickup, "_get", _blocked)


@pytest.fixture(autouse=True)
def _isolate_projects_dir(tmp_path, monkeypatch):
    """Pin the commit scanner at an empty tmp dir.

    `scribejay/sources/git.py` *reads the machine*: `_projects_dir()` defaults
    to the developer's real ~/Projects, and `daily_commits` walks every
    checkout under it, shelling out to git for each one. So an unpinned test
    would depend on which repos they happen to have cloned, and would spend a
    few dozen subprocesses per test finding out.

    This is not only about determinism, though. `fetch_repos()`
    runs `git fetch --all` on every checkout it finds — real network egress to
    every configured remote, and a write into the .git directory of the user's
    actual repositories (this checkout among them). That is the one path in
    ScribeJay that mutates something outside its own tree.

    `_projects_dir()` reads the env on every call, so the env var is enough;
    test_git.py points it at its own fixture tree per-test. This is the
    backstop that makes missing one harmless."""
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects_dir"))


@pytest.fixture(autouse=True)
def _block_gemini_client(monkeypatch):
    def _no_real_gemini(*a, **k):
        raise RuntimeError(
            "real Gemini client blocked in tests — stub "
            "scribejay.core.backends.gemini._gemini_client")
    monkeypatch.setattr(_gemini_backend, "_gemini_client", _no_real_gemini)


@pytest.fixture(autouse=True)
def _block_openrouter_egress(monkeypatch):
    """The second cloud backend, guarded the same way as the first.

    _post() resolves the user's real OPENROUTER_API_KEY through the same
    layers a scheduled run does, so an unstubbed call is live, billed egress
    to openrouter.ai. test_openrouter_backend.py re-patches this per test."""
    def _no_real_openrouter(*a, **k):
        raise RuntimeError(
            "real OpenRouter call blocked in tests — stub "
            "scribejay.core.backends.openrouter._post")
    monkeypatch.setattr(_openrouter_backend, "_post", _no_real_openrouter)


@pytest.fixture(autouse=True)
def _isolate_settings_file(tmp_path, monkeypatch):
    """Per-test settings isolation, behind the import-time redirect above.

    The redirect keeps the suite off the real file; this keeps tests off each
    other's, so a test that writes settings (the migration's, the settings
    screen's later) cannot leak into the next one. config.reload() is called
    for both directions so the in-memory CONFIG matches the empty directory."""
    monkeypatch.setenv("SCRIBEJAY_CONFIG_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("SCRIBEJAY_ENV_FILE", str(tmp_path / "absent.env"))
    _config.reload()
    yield
    _config.STARTUP_WARNINGS.clear()


@pytest.fixture(autouse=True)
def _enable_every_feature(monkeypatch):
    """Turn every feature explicitly on for the suite.

    core/features.py answers an unanswered toggle by asking the machine whether
    the feature is set up — and under the isolation above the answer is always
    "no": there are no credentials, and PROJECTS_DIR and the transcript dirs
    are empty tmp paths. So without this every task's registry guard fires and
    485 tests exercise a four-line skip instead of the task.

    Explicitly ON rather than left to the probe, because the probe reads the
    developer's real machine for chrome and google — which is exactly the
    coupling the Phase 2 redirects removed. tests/test_registry.py and
    tests/test_features.py re-patch these per test to exercise the gate itself.
    """
    for name in _features.NAMES:
        monkeypatch.setenv(_features.setting_key(name), "1")


class _KeychainWrite(BaseException):
    """Deliberately NOT an Exception: core/secrets.py catches OSError and
    SubprocessError to degrade on a missing `security` binary, so an ordinary
    error raised here would be swallowed by the code it is guarding and the
    test would pass having proved nothing."""


@pytest.fixture(autouse=True)
def _block_keychain(monkeypatch):
    """Stub the one subprocess choke point in core/secrets.py.

    Reads answer "no such item" (exit 44) rather than raising, because
    resolve_key() consults the Keychain on every credential miss and that
    degrade path is exercised all over the suite — it must stay a plain None.
    Writes raise: add/delete-generic-password would mutate the developer's own
    login Keychain, which is production state in the most literal sense.
    tests/test_secrets.py re-patches this per test to exercise the real code."""
    class _NotFound:
        returncode = 44
        stdout = ""
        stderr = ""

    def _stub(args, stdin=None):
        if args and args[0] != "find-generic-password":
            raise _KeychainWrite(
                f"a test tried to write the real Keychain ({args[0]}) — stub "
                "scribejay.core.secrets._run in that test."
            )
        return _NotFound()

    monkeypatch.setattr(_secrets, "_run", _stub)


class _LaunchctlCall(BaseException):
    """Deliberately NOT an Exception. schedule.install() ignores a bootout
    failure by design (an agent that was not loaded is fine), so an ordinary
    error raised here would be swallowed by the code it is guarding."""


@pytest.fixture(autouse=True)
def _isolate_launch_agents(tmp_path, monkeypatch):
    """Point the plist writer at tmp and make launchctl raise.

    `scribejay/cli/schedule.py` writes into ~/Library/LaunchAgents and then
    bootstraps each file — the user's real schedule, and the one piece of
    production state in this repo that another human's Mac depends on being
    correct. tests/test_schedule.py re-patches `_launchctl` per test to assert
    what would have been run."""
    monkeypatch.setattr(_schedule, "LAUNCH_AGENTS", tmp_path / "LaunchAgents")

    def _blocked(*args):
        raise _LaunchctlCall(
            f"a test reached the real launchctl ({' '.join(args)}) — stub "
            "scribejay.cli.schedule._launchctl in that test."
        )

    monkeypatch.setattr(_schedule, "_launchctl", _blocked)


@pytest.fixture(autouse=True)
def _block_browser_open(monkeypatch):
    """settings_server.serve() opens a browser window. Nothing in the suite
    calls serve(), and this is the backstop that keeps it that way harmless."""
    def _blocked(*a, **k):
        raise RuntimeError("a test tried to open a real browser window")

    monkeypatch.setattr(_settings_server.webbrowser, "open", _blocked)


class _WebFetchEgress(BaseException):
    """Deliberately NOT an Exception. fetch_local() ends in
    `except Exception: return http_error(e)` and fetch_page() drops any error
    and moves on, so an ordinary error raised here would be swallowed by the
    very code it guards: the test would pass having proved nothing, and a real
    run would still have hit the network."""


@pytest.fixture(autouse=True)
def _block_web_fetch_egress(tmp_path, monkeypatch):
    """Stub the fetch, and redirect the cache off the real one.

    Both halves are suite-wide: the fetcher GETs whatever url a fixture happens
    to carry, and the cache matters too — left alone, a test would read
    ~/.scribejay/web_fetch_cache.json and could write fixture text into it,
    which a later real run would then serve as if it had been fetched.
    tests/test_web_fetch.py re-patches these per test.
    """
    def _blocked(name):
        def _raise(*a, **k):
            raise _WebFetchEgress(
                f"a test reached the live web ({name}) — stub "
                f"scribejay.sources.web_fetch.{name} in that test.")
        return _raise

    monkeypatch.setattr(_web_fetch, "fetch_local", _blocked("fetch_local"))
    monkeypatch.setattr(_web_fetch, "cache_path",
                        lambda: tmp_path / "web_fetch_cache.json")
