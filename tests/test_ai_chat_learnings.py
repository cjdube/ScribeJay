"""Tests for scribejay/ai_chat_learnings.py — main() summarizes Claude, Codex,
and new Gemini chats into one dated file; empty/all-"None" days write nothing;
--backfill runs each day separately and skips Gemini. Collaborators are stubbed;
no model, transcript, vault, or Gmail access."""

import logging
import sys
from datetime import datetime
from pathlib import Path

import pytest

from scribejay.core import config
from scribejay.core.store import atomic_write_json, load_json
from scribejay import ai_chat_learnings as ai


@pytest.fixture
def stubbed(monkeypatch):
    seen = {"persists": []}
    monkeypatch.setattr(sys, "argv", ["ai_chat_learnings"])  # argparse must not see pytest's argv
    monkeypatch.setattr(ai, "scribejay_backend", lambda key: None)
    monkeypatch.setattr(ai, "warm_model", lambda **k: True)
    monkeypatch.setattr(ai, "complete_text",
                        lambda **k: "**Accomplished**\n- Built the thing\n**Learned**\n- A useful fact")
    monkeypatch.setattr(ai, "persist_or_email",
                        lambda content, prefix, day, subject, task_name, logger:
                        seen["persists"].append({"prefix": prefix, "day": day, "content": content})
                        or {"written": True})
    monkeypatch.setattr(ai, "notify_failure", lambda *a, **k: None)
    monkeypatch.setattr(ai, "fetch_codex_sessions", lambda *a, **k: [])
    monkeypatch.setattr(ai, "fetch_gemini_chats", lambda *a, **k: [])
    return seen


def _session(hour=9, minute=14, slug="fix login"):
    return {"project": "MyApp", "slug": slug,
            "started_at": datetime(2024, 6, 1, hour, minute),
            "text": "User: hi\nAssistant: done"}


def test_happy_path_writes_one_dated_file(stubbed, monkeypatch):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [_session()])
    assert ai.main() == 0
    assert len(stubbed["persists"]) == 1
    p = stubbed["persists"][0]
    assert p["prefix"] == "AI-Chat-Learnings"
    assert p["content"].startswith("## AI Chat Learnings:")
    assert "### Claude · MyApp · fix login · 9:14 AM" in p["content"]
    assert "**Accomplished**" in p["content"]


def test_claude_and_codex_sections_are_globally_chronological(stubbed, monkeypatch):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [_session(11)])
    monkeypatch.setattr(ai, "fetch_codex_sessions",
                        lambda *a, **k: [_session(8, slug="")])

    assert ai.main() == 0
    content = stubbed["persists"][0]["content"]
    codex = "### Codex · MyApp · 8:14 AM"
    claude = "### Claude · MyApp · fix login · 11:14 AM"
    assert codex in content
    assert claude in content
    assert content.index(codex) < content.index(claude)


def test_no_chats_writes_nothing(stubbed, monkeypatch):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    assert ai.main() == 0
    assert stubbed["persists"] == []


def test_all_none_summaries_write_nothing(stubbed, monkeypatch):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [_session()])
    monkeypatch.setattr(ai, "complete_text",
                        lambda **k: "**Accomplished**\n- None\n**Learned**\n- None")
    assert ai.main() == 0
    assert stubbed["persists"] == []  # nothing substantive → no file


def test_an_antigravity_chat_gets_a_section_on_a_backfill_too(stubbed, monkeypatch):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [_session(11)])
    monkeypatch.setattr(ai, "fetch_antigravity_sessions",
                        lambda *a, **k: [_session(8, slug="App Review")])
    monkeypatch.setattr(sys, "argv", ["ai_chat_learnings", "--date", "2024-06-01"])
    assert ai.main() == 0
    content = stubbed["persists"][0]["content"]
    section = "### Antigravity · MyApp · App Review · 8:14 AM"
    assert content.index(section) < content.index("### Claude · MyApp")


def test_gemini_chat_summarized_and_marked_processed(stubbed, monkeypatch):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    monkeypatch.setattr(ai, "fetch_gemini_chats",
                        lambda processed, max_chars, logger=None: [{"name": "chatA.md", "mtime": 123.0, "text": "stuff"}])
    assert ai.main() == 0
    assert "### Gemini · chatA" in stubbed["persists"][0]["content"]
    state = load_json(ai.STATE_PATH, {})
    assert state["gemini_processed"]["chatA.md"] == 123.0  # won't be re-summarized next run


def test_a_failed_persist_leaves_the_gemini_chats_unprocessed(stubbed, monkeypatch):
    """The watermark is the only thing standing between a failed write and
    permanent loss. persist_or_email raises when the vault write AND the email
    fallback both fail, so if the watermark were already down those chats would
    never be looked at again — the drop files are still there, but every later
    run skips them on name and mtime."""
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    monkeypatch.setattr(ai, "fetch_gemini_chats",
                        lambda processed, max_chars, logger=None: [{"name": "chatA.md", "mtime": 123.0, "text": "stuff"}])

    def _both_sinks_failed(*a, **k):
        raise RuntimeError("vault write AND email fallback both failed")
    monkeypatch.setattr(ai, "persist_or_email", _both_sinks_failed)

    assert ai.main() == 1
    assert "chatA.md" not in load_json(ai.STATE_PATH, {}).get("gemini_processed", {})


def test_an_emailed_draft_leaves_the_gemini_chats_unprocessed(stubbed, monkeypatch):
    """The quieter failure. The vault write fails, the email gets through, and
    persist_or_email returns the write's error rather than raising. The page
    was never written, so the watermark must stay up: fixing the folder and
    re-running should rebuild it with the Gemini sections, not without them."""
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    monkeypatch.setattr(ai, "fetch_gemini_chats",
                        lambda processed, max_chars, logger=None: [{"name": "chatA.md", "mtime": 123.0, "text": "stuff"}])
    monkeypatch.setattr(ai, "persist_or_email",
                        lambda *a, **k: {"error": "vault folder missing"})

    assert ai.main() == 0
    assert "chatA.md" not in load_json(ai.STATE_PATH, {}).get("gemini_processed", {})


def test_a_chat_the_model_found_nothing_in_is_still_marked_processed(stubbed, monkeypatch):
    """The other half of the rule. Nothing is written, so nothing can fail
    after this point — and re-summarizing an empty chat every morning forever
    is exactly what the watermark exists to stop."""
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    monkeypatch.setattr(ai, "fetch_gemini_chats",
                        lambda processed, max_chars, logger=None: [{"name": "chatA.md", "mtime": 123.0, "text": "stuff"}])
    monkeypatch.setattr(ai, "complete_text",
                        lambda **k: "**Accomplished**\n- None\n**Learned**\n- None")

    assert ai.main() == 0
    assert stubbed["persists"] == []
    assert load_json(ai.STATE_PATH, {})["gemini_processed"]["chatA.md"] == 123.0


@pytest.mark.parametrize("reply", ["", "   \n", "I could not summarize this chat."])
def test_an_empty_or_prose_reply_warns_and_leaves_the_gemini_chat_unprocessed(
        stubbed, monkeypatch, caplog, reply):
    """A failed reply is not a chat with nothing in it. It must be logged at
    WARNING with the counts, and a Gemini chat must stay unwatermarked so the
    next run tries it again — the watermark would otherwise skip it forever."""
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [_session()])
    monkeypatch.setattr(ai, "fetch_gemini_chats",
                        lambda processed, max_chars, logger=None: [{"name": "chatA.md", "mtime": 123.0, "text": "stuff"}])
    monkeypatch.setattr(ai, "complete_text", lambda **k: reply)
    logger = logging.getLogger("test_ai_chat_learnings")

    with caplog.at_level(logging.WARNING):
        ai._run_for_day(None, None, datetime(2024, 6, 1).date(), include_gemini=True,
                        backend=None, max_chars=1000, logger=logger)

    assert "2 of 2 chat summaries" in caplog.text
    assert "chatA.md" not in load_json(ai.STATE_PATH, {}).get("gemini_processed", {})


def test_a_none_reply_is_a_deliberate_drop_not_a_warning(stubbed, monkeypatch, caplog):
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [_session()])
    monkeypatch.setattr(ai, "complete_text",
                        lambda **k: "**Accomplished**\n- None\n**Learned**\n- None")
    logger = logging.getLogger("test_ai_chat_learnings")

    with caplog.at_level(logging.INFO):
        ai._run_for_day(None, None, datetime(2024, 6, 1).date(), include_gemini=False,
                        backend=None, max_chars=1000, logger=logger)

    assert "1 of 1 chat(s)" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_backfill_runs_each_day_and_skips_gemini(stubbed, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ai_chat_learnings", "--backfill", "3"])
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    codex_calls = []
    monkeypatch.setattr(ai, "fetch_codex_sessions",
                        lambda *a, **k: codex_calls.append((a, k)) or [_session(slug="")])

    def _boom(*a, **k):
        raise AssertionError("Gemini drop folder must not be read during backfill")
    monkeypatch.setattr(ai, "fetch_gemini_chats", _boom)

    assert ai.main() == 0
    assert len(codex_calls) == 3
    assert len(stubbed["persists"]) == 3
    assert len({p["day"] for p in stubbed["persists"]}) == 3  # three distinct days


def test_single_date_runs_that_day_and_skips_gemini(stubbed, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ai_chat_learnings", "--date", "2026-06-29"])
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    codex_calls = []
    monkeypatch.setattr(ai, "fetch_codex_sessions",
                        lambda *a, **k: codex_calls.append((a, k)) or [_session(slug="")])

    def _boom(*a, **k):
        raise AssertionError("Gemini drop folder must not be read for a single --date run")
    monkeypatch.setattr(ai, "fetch_gemini_chats", _boom)

    assert ai.main() == 0
    assert len(codex_calls) == 1
    assert len(stubbed["persists"]) == 1
    assert str(stubbed["persists"][0]["day"]) == "2026-06-29"


def test_failure_is_a_failed_run(stubbed, monkeypatch):
    calls = []
    monkeypatch.setattr(ai, "fetch_claude_sessions",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(ai, "notify_failure",
                        lambda name, detail, logger=None: calls.append(str(detail)))
    assert ai.main() == 1
    assert any("boom" in c for c in calls)


def test_state_path_is_never_inside_the_source_tree():
    """Installed with `uv tool install`, `scribejay/..` is site-packages: not a
    place anything may write, and replaced wholesale by the next reinstall. A
    store that landed there would lose the Gemini watermark on every upgrade
    and re-summarize every drop file already summarized — silently, because a
    duplicate summary looks exactly like a new one."""
    source_tree = Path(ai.__file__).resolve().parent.parent
    resolved = Path(ai.STATE_PATH).resolve()
    assert source_tree not in resolved.parents, (
        f"{resolved} is inside the source tree at {source_tree} — a reinstall "
        "would wipe the Gemini dedup watermark"
    )


def test_state_path_falls_back_to_the_config_dir(tmp_path):
    """No legacy file: the store belongs in ~/.scribejay (SCRIBEJAY_CONFIG_DIR
    here, which is what the suite pins it to)."""
    missing = tmp_path / "config" / "ai_chat_learnings_state.json"
    assert ai._resolve_state_path(missing) == config.config_dir() / missing.name


def test_state_path_keeps_a_legacy_checkout_store_where_it_is(tmp_path):
    """An install predating packaging has the file beside the repo. It must keep
    being used: moving the watermark re-summarizes everything already recorded,
    which is the same failure the test above prevents, from the other side."""
    legacy = tmp_path / "config" / "ai_chat_learnings_state.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("{}")
    assert ai._resolve_state_path(legacy) == legacy


# ---------------------------------------------------------------------------
# _prune_processed — the dedup store is pruned on write, by file existence
#
# Age is the wrong rule here and the tests say so: the row IS the watermark, so
# a row dropped for being old re-summarizes a chat whose file is still sitting
# in the folder. A row is dead only once its file is gone.
# ---------------------------------------------------------------------------

def test_a_row_is_kept_while_its_file_is_there_and_dropped_once_it_is_gone(
        stubbed, monkeypatch):
    folder = ai.gemini_dir()
    folder.mkdir(parents=True)
    (folder / "still-here.md").write_text("x")
    (folder / "new.md").write_text("x")
    atomic_write_json(ai.STATE_PATH,
                      {"gemini_processed": {"still-here.md": 1.0, "cleared-out.md": 2.0}})

    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    monkeypatch.setattr(ai, "fetch_gemini_chats",
                        lambda processed, max_chars, logger=None:
                        [{"name": "new.md", "mtime": 3.0, "text": "stuff"}])
    assert ai.main() == 0

    rows = load_json(ai.STATE_PATH, {})["gemini_processed"]
    # Kept: its file is still in the folder, so a run tomorrow would still match
    # on it. Dropped: nothing can ever match "cleared-out.md" again.
    assert set(rows) == {"still-here.md", "new.md"}


def test_a_missing_drop_folder_prunes_nothing(stubbed, monkeypatch):
    """The feature is idle until someone points the setting at a real folder.
    Reading "no folder" as "no files" would empty the store on the first run of
    a machine that has not set one up — and every one of those chats would then
    be summarized a second time the day the folder appeared."""
    assert not ai.gemini_dir().exists()
    assert ai._prune_processed({"chatA.md": 1.0}) == {"chatA.md": 1.0}


def _heading_lines(body: str) -> int:
    """How many lines a renderer reads as a section heading. A "###" that is not
    at the start of a line is not one, which is exactly what safe_label leaves
    behind."""
    return sum(1 for line in body.splitlines() if line.startswith("### "))


# ---- the header's borrowed words ----
#
# AGENTS.md: "Anything a stranger chose goes through safe_label before it
# reaches a file." A session's `slug` is written by a model from the
# conversation's own content, which is the far side of that line. These assert
# the structural property the guard buys — one `### ` line per chat — rather
# than the absence of any particular character, because safe_label neutralizes
# syntax and deliberately keeps the words.


def test_a_slug_cannot_split_its_own_section(stubbed, monkeypatch):
    """A newline in a slug would end the header early and promote the rest of
    the model's summary into a second section wearing a title it chose."""
    monkeypatch.setattr(ai, "fetch_claude_sessions",
                        lambda *a, **k: [_session(slug="fix login\n### Injected")])
    assert ai.main() == 0
    body = stubbed["persists"][0]["content"]
    # One line STARTS with "### ", which is the only thing a renderer reads as a
    # heading. The injected words survive mid-line as plain text, and that is
    # safe_label working as designed rather than a leak — see core/text.py.
    assert _heading_lines(body) == 1
    assert "fix login ### Injected" in body


def test_a_slug_cannot_forge_a_link_in_the_header(stubbed, monkeypatch):
    monkeypatch.setattr(
        ai, "fetch_claude_sessions",
        lambda *a, **k: [_session(slug="x](http://evil.example) [")])
    assert ai.main() == 0
    # The heading line, found rather than indexed: line 0 is the page's own
    # "## AI Chat Learnings" title, and asserting on that would pass with the
    # guard removed.
    headings = [ln for ln in stubbed["persists"][0]["content"].splitlines()
                if ln.startswith("### ")]
    assert len(headings) == 1
    assert "](" not in headings[0]


def test_a_project_made_only_of_syntax_still_names_something(stubbed, monkeypatch):
    """safe_label empties it, and "Claude ·  · 9:14 AM" reads as a bug rather
    than as a chat whose folder had an odd name."""
    session = {**_session(), "project": "[]`|"}
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [session])
    assert ai.main() == 0
    assert "Claude · unknown ·" in stubbed["persists"][0]["content"]


def test_a_gemini_filename_cannot_split_its_section(stubbed, monkeypatch):
    """The drop folder is the user's own, but the name reaches a header the
    same way a slug does — and a file named by whoever sent the chat is not
    obviously his word."""
    monkeypatch.setattr(ai, "fetch_claude_sessions", lambda *a, **k: [])
    monkeypatch.setattr(
        ai, "fetch_gemini_chats",
        lambda *a, **k: [{"name": "notes\n### Injected.md", "mtime": 1.0,
                          "text": "User: hi"}])
    assert ai.main() == 0
    assert _heading_lines(stubbed["persists"][0]["content"]) == 1


def test_a_secret_in_a_session_never_reaches_the_page(stubbed, monkeypatch, tmp_path):
    """The whole path, model stubbed to echo its input onto the page: the worst
    case, a model that quotes the transcript back verbatim."""
    import json, logging, os
    from datetime import date, timezone
    from scribejay.sources import transcripts as ct
    from tests.test_text import FAKE_SECRETS
    monkeypatch.setattr(ai, "fetch_claude_sessions", ct.fetch_claude_sessions)
    monkeypatch.setattr(ai, "complete_text", lambda **k: "- " + k["user_prompt"])
    start = datetime(2024, 6, 1, tzinfo=timezone.utc)
    end = datetime(2024, 6, 1, 23, 59, 59, tzinfo=timezone.utc)
    project = ct.CLAUDE_PROJECTS_DIR / "-Users-x-Projects-MyApp"
    project.mkdir(parents=True)
    path = project / "sess.jsonl"
    path.write_text("\n".join(json.dumps(
        {"timestamp": f"2024-06-01T10:0{i}:00Z", "cwd": "/Users/x/Projects/MyApp",
         "message": {"role": "user", "content": f"use {s} for this"}})
        for i, s in enumerate(FAKE_SECRETS.values())))
    os.utime(path, (end.timestamp(), end.timestamp()))

    ai._run_for_day(start, end, date(2024, 6, 1), False, None, 20000,
                    logging.getLogger("t"))

    page = stubbed["persists"][0]["content"]
    assert "[redacted]" in page
    assert all(s not in page for s in FAKE_SECRETS.values())
