"""Tests for scribejay/sources/transcripts.py — parsing Claude Code and Codex
Desktop session logs, Antigravity conversations and the Gemini drop folder. All sources are redirected to
tmp_path by conftest, so these never touch real transcripts or the user's vault."""

import json
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scribejay.sources import transcripts as ct

DAY = date(2024, 6, 1)
START = datetime(2024, 6, 1, 0, 0, 0, tzinfo=timezone.utc)
END = datetime(2024, 6, 1, 23, 59, 59, tzinfo=timezone.utc)


def _ts(day, hour, minute=0):
    return datetime(2024, 6, day, hour, minute, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def _write_session(lines: list[dict]) -> None:
    project_dir = ct.CLAUDE_PROJECTS_DIR / "-Users-x-Projects-MyApp"
    project_dir.mkdir(parents=True)
    path = project_dir / "sess.jsonl"
    path.write_text("\n".join(json.dumps(rec) for rec in lines))
    # Pin mtime inside the day so the append-only prefilter can't skip it,
    # independent of the machine's wall clock.
    os.utime(path, (END.timestamp(), END.timestamp()))


def _write_codex_session(lines: list[dict], name="session", meta=None,
                         mtime=None) -> Path:
    day_dir = ct.CODEX_SESSIONS_DIR / "2024" / "06" / "01"
    day_dir.mkdir(parents=True, exist_ok=True)
    path = day_dir / f"{name}.jsonl"
    payload = {
        "id": name,
        "timestamp": _ts(1, 9),
        "cwd": "/Users/x/Projects/MyApp",
        "originator": "Codex Desktop",
        "source": "vscode",
        "thread_source": "user",
        "history_mode": "paginated",
    }
    if meta:
        payload.update(meta)
    records = [{"timestamp": _ts(1, 9), "type": "session_meta", "payload": payload}, *lines]
    path.write_text("\n".join(json.dumps(record) for record in records))
    stamp = END.timestamp() if mtime is None else mtime
    os.utime(path, (stamp, stamp))
    return path


def test_fetch_claude_sessions_extracts_text_and_drops_noise():
    _write_session([
        {"timestamp": _ts(1, 10, 0), "cwd": "/Users/x/Projects/MyApp", "slug": "fix login",
         "message": {"role": "user",
                     "content": "Please fix the <system-reminder>ignore me</system-reminder>login bug"}},
        {"timestamp": _ts(1, 10, 1),
         "message": {"role": "assistant", "content": [
             {"type": "text", "text": "Fixed the login bug."},
             {"type": "tool_use", "name": "Edit", "input": {}}]}},
        # tool result echoed as role=user — dropped via toolUseResult
        {"timestamp": _ts(1, 10, 2), "toolUseResult": {"ok": True},
         "message": {"role": "user", "content": [{"type": "tool_result", "content": "SECRET_TOOL_OUTPUT"}]}},
        # subagent sidechain — dropped
        {"timestamp": _ts(1, 10, 3), "isSidechain": True,
         "message": {"role": "assistant", "content": [{"type": "text", "text": "SIDECHAIN_NOISE"}]}},
        # next day — outside the window
        {"timestamp": _ts(2, 10, 0), "message": {"role": "user", "content": "NEXTDAY stuff"}},
    ])

    sessions = ct.fetch_claude_sessions(START, END)
    assert len(sessions) == 1
    s = sessions[0]
    assert s["project"] == "MyApp"
    assert s["slug"] == "fix login"
    assert s["started_at"] == datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    assert "User: Please fix the login bug" in s["text"]   # reminder stripped
    assert "Assistant: Fixed the login bug." in s["text"]
    assert "SECRET_TOOL_OUTPUT" not in s["text"]
    assert "SIDECHAIN_NOISE" not in s["text"]
    assert "NEXTDAY" not in s["text"]


def test_fetch_claude_sessions_empty_when_store_absent():
    # conftest points CLAUDE_PROJECTS_DIR at a tmp dir that this test never creates.
    assert ct.fetch_claude_sessions(START, END) == []


def test_claude_projects_dir_honors_claude_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "alternate-claude"))
    assert ct.claude_projects_dir() == tmp_path / "alternate-claude" / "projects"


def test_fetch_codex_sessions_extracts_visible_text_and_drops_noise(caplog):
    _write_codex_session([
        {"timestamp": _ts(1, 10), "type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "<environment_context>noise</environment_context>"},
                {"type": "input_text", "text": "# AGENTS.md instructions for /tmp\nnoise"},
                {"type": "input_text", "text": "Build the transcript reader"},
            ]}},
        {"timestamp": _ts(1, 10, 1), "type": "response_item", "payload": {
            "type": "message", "role": "developer",
            "content": [{"type": "input_text", "text": "DEVELOPER_NOISE"}]}},
        {"timestamp": _ts(1, 10, 2), "type": "response_item", "payload": {
            "type": "message", "role": "assistant", "phase": "commentary",
            "content": [{"type": "output_text", "text": "I am checking the format."}]}},
        {"timestamp": _ts(1, 10, 3), "type": "reasoning", "payload": {
            "summary": [{"type": "summary_text", "text": "PRIVATE_REASONING"}]}},
        {"timestamp": _ts(1, 10, 4), "type": "response_item", "payload": {
            "type": "message", "role": "assistant", "phase": "final_answer",
            "content": [{"type": "output_text", "text": "Implemented and tested it."}]}},
        # Visible text outside the selected local day must not leak in.
        {"timestamp": _ts(2, 10), "type": "response_item", "payload": {
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": "NEXT_DAY"}]}},
    ])

    with caplog.at_level(logging.WARNING):
        sessions = ct.fetch_codex_sessions(START, END, logger=logging.getLogger("codex-test"))

    assert len(sessions) == 1
    session = sessions[0]
    assert session["project"] == "MyApp"
    assert session["slug"] == ""
    assert session["started_at"] == datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    assert "User: Build the transcript reader" in session["text"]
    assert "Assistant: I am checking the format." in session["text"]
    assert "Assistant: Implemented and tested it." in session["text"]
    assert "environment_context" not in session["text"]
    assert "AGENTS.md" not in session["text"]
    assert "DEVELOPER_NOISE" not in session["text"]
    assert "PRIVATE_REASONING" not in session["text"]
    assert "NEXT_DAY" not in session["text"]
    assert caplog.text == ""


def test_fetch_codex_sessions_excludes_imported_onboarding_and_children():
    message = {"timestamp": _ts(1, 10), "type": "response_item", "payload": {
        "type": "message", "role": "user",
        "content": [{"type": "input_text", "text": "must not appear"}]}}
    _write_codex_session([message], "imported", {
        "thread_source": None, "history_mode": "legacy",
    })
    _write_codex_session([message], "onboarding", {"thread_source": "onboarding_checklist"})
    _write_codex_session([message], "guardian", {
        "thread_source": "guardian_review", "source": {"subagent": {"other": "guardian"}},
    })

    assert ct.fetch_codex_sessions(START, END) == []
    assert ct.fetch_codex_session_activity(START, END) == []


def test_fetch_codex_sessions_sorts_and_compacts():
    _write_codex_session([{"timestamp": _ts(1, 14), "type": "response_item", "payload": {
        "type": "message", "role": "user",
        "content": [{"type": "input_text", "text": "L" * 100}]}}], "late")
    _write_codex_session([{"timestamp": _ts(1, 9), "type": "response_item", "payload": {
        "type": "message", "role": "user",
        "content": [{"type": "input_text", "text": "E" * 100}]}}], "early")

    sessions = ct.fetch_codex_sessions(START, END, max_chars=60)

    assert [session["started_at"].hour for session in sessions] == [9, 14]
    assert all("trimmed" in session["text"] for session in sessions)


def test_fetch_codex_sessions_skips_stale_file():
    _write_codex_session([{"timestamp": _ts(1, 10), "type": "response_item", "payload": {
        "type": "message", "role": "user",
        "content": [{"type": "input_text", "text": "stale"}]}}],
        mtime=START.timestamp() - 1)
    assert ct.fetch_codex_sessions(START, END) == []
    assert ct.fetch_codex_session_activity(START, END) == []


def test_fetch_codex_sessions_warns_on_private_format_drift(caplog):
    _write_codex_session([{"timestamp": _ts(1, 10), "type": "response_item", "payload": {
        "type": "message", "role": "assistant",
        "content": [{"type": "output_text", "text": "unphased answer"}]}}])

    with caplog.at_level(logging.WARNING):
        assert ct.fetch_codex_sessions(
            START, END, logger=logging.getLogger("codex-test")
        ) == []
        activity = ct.fetch_codex_session_activity(
            START, END, logger=logging.getLogger("codex-test")
        )

    assert "unknown phase" in caplog.text
    assert "no extractable turns" in caplog.text
    assert len(activity) == 2
    assert all(event["text"] is None for event in activity)


def test_fetch_codex_sessions_warns_on_malformed_metadata(caplog):
    day_dir = ct.CODEX_SESSIONS_DIR / "2024" / "06" / "01"
    day_dir.mkdir(parents=True)
    path = day_dir / "broken.jsonl"
    path.write_text("not json\n")
    os.utime(path, (END.timestamp(), END.timestamp()))

    with caplog.at_level(logging.WARNING):
        assert ct.fetch_codex_sessions(
            START, END, logger=logging.getLogger("codex-test")
        ) == []
        assert ct.fetch_codex_session_activity(
            START, END, logger=logging.getLogger("codex-test")
        ) == []
    assert "malformed metadata" in caplog.text


def test_fetch_codex_sessions_empty_when_store_absent():
    assert ct.fetch_codex_sessions(START, END) == []
    assert ct.fetch_codex_session_activity(START, END) == []


def test_codex_sessions_dir_honors_codex_home(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "alternate-codex"))
    assert ct.codex_sessions_dir() == tmp_path / "alternate-codex" / "sessions"


def test_fetch_gemini_chats_unprocessed_and_dedup():
    d = ct.gemini_dir()
    d.mkdir(parents=True)
    (d / "a.md").write_text("chat A content")
    (d / "b.txt").write_text("chat B content")
    (d / "note.png").write_text("not a transcript")  # wrong extension
    (d / "empty.md").write_text("   ")               # blank

    res = ct.fetch_gemini_chats({})
    assert {r["name"] for r in res} == {"a.md", "b.txt"}

    a_mtime = (d / "a.md").stat().st_mtime
    res2 = ct.fetch_gemini_chats({"a.md": a_mtime})
    assert {r["name"] for r in res2} == {"b.txt"}  # already-processed a.md skipped


def test_fetch_gemini_chats_empty_when_folder_absent():
    assert ct.fetch_gemini_chats({}) == []


def test_gemini_dir_expands_a_tilde_path(monkeypatch):
    # .env.example documents this var with a ~ prefix. Unexpanded, the literal
    # "~/..." dir never exists and every dropped chat is silently skipped.
    monkeypatch.setenv("SCRIBEJAY_GEMINI_CHATS_DIR", "~/Vaults/llm-wiki-learnings/gemini_inbox")
    resolved = ct.gemini_dir()
    assert "~" not in str(resolved)
    assert resolved == Path.home() / "Vaults" / "llm-wiki-learnings" / "gemini_inbox"


def test_fetch_session_activity_keeps_every_timestamped_event():
    _write_session([
        {"timestamp": _ts(1, 10, 0), "cwd": "/Users/x/Projects/MyApp", "slug": "fix login",
         "message": {"role": "user", "content": "Please fix the login bug"}},
        # tool traffic carries no text but IS working time — the difference from
        # fetch_claude_sessions, which drops these entirely.
        {"timestamp": _ts(1, 10, 2), "toolUseResult": {"ok": True},
         "message": {"role": "user", "content": [{"type": "tool_result", "content": "out"}]}},
        {"timestamp": _ts(1, 10, 5), "isSidechain": True,
         "message": {"role": "assistant", "content": [{"type": "text", "text": "subagent"}]}},
        # no timestamp at all — nothing to place on a timeline
        {"message": {"role": "user", "content": "undated"}},
        {"timestamp": _ts(2, 10, 0), "message": {"role": "user", "content": "next day"}},
    ])

    events = ct.fetch_session_activity(START, END)

    assert [e["ts"].hour for e in events] == [10, 10, 10]
    assert [e["ts"].minute for e in events] == [0, 2, 5]
    assert {e["project"] for e in events} == {"MyApp"}
    assert {e["slug"] for e in events} == {"fix login"}
    assert {e["session"] for e in events} == {"sess"}
    # Only the first event said anything a human wrote.
    assert [bool(e["text"]) for e in events] == [True, False, False]


def test_fetch_codex_session_activity_keeps_every_top_level_timestamp():
    _write_codex_session([
        {"timestamp": _ts(1, 10), "type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "Build the activity reader"},
            ]}},
        {"timestamp": _ts(1, 10, 2), "type": "reasoning", "payload": {
            "summary": [{"type": "summary_text", "text": "PRIVATE_REASONING"}]}},
        {"timestamp": _ts(1, 10, 4), "type": "response_item", "payload": {
            "type": "function_call", "name": "exec_command", "arguments": "{}"}},
        {"timestamp": _ts(1, 10, 6), "type": "response_item", "payload": {
            "type": "message", "role": "assistant", "phase": "commentary",
            "content": [{"type": "output_text", "text": "Checking the records."}]}},
        {"timestamp": _ts(2, 10), "type": "event_msg", "payload": {}},
        {"type": "event_msg", "payload": {}},
    ])

    events = ct.fetch_codex_session_activity(START, END)

    # session_meta itself is timestamped and therefore starts the activity beat.
    assert [(event["ts"].hour, event["ts"].minute) for event in events] == [
        (9, 0), (10, 0), (10, 2), (10, 4), (10, 6),
    ]
    assert {event["project"] for event in events} == {"MyApp"}
    assert {event["slug"] for event in events} == {""}
    assert {event["session"] for event in events} == {"session"}
    assert [bool(event["text"]) for event in events] == [False, True, False, False, True]
    assert "PRIVATE_REASONING" not in "\n".join(event["text"] or "" for event in events)


def test_fetch_codex_session_activity_sorts_across_tasks():
    _write_codex_session([
        {"timestamp": _ts(1, 14), "type": "event_msg", "payload": {}},
    ], "late", {"timestamp": _ts(1, 14)})
    _write_codex_session([
        {"timestamp": _ts(1, 9), "type": "event_msg", "payload": {}},
    ], "early")

    events = ct.fetch_codex_session_activity(START, END)

    assert [event["ts"].hour for event in events] == [9, 9, 9, 14]


def test_fetch_codex_session_activity_uses_the_callers_local_day():
    local_tz = timezone(timedelta(hours=-4))
    local_start = datetime(2024, 6, 1, 0, 0, tzinfo=local_tz)
    local_end = datetime(2024, 6, 1, 23, 59, 59, tzinfo=local_tz)
    _write_codex_session([
        # 10 PM on June 1 locally: included even though its UTC date is June 2.
        {"timestamp": _ts(2, 2), "type": "event_msg", "payload": {}},
        # 1 AM on June 2 locally: outside the selected local day.
        {"timestamp": _ts(2, 5), "type": "event_msg", "payload": {}},
    ])

    events = ct.fetch_codex_session_activity(local_start, local_end)

    assert events[-1]["ts"] == datetime(2024, 6, 1, 22, 0, tzinfo=local_tz)


def test_fetch_session_activity_falls_back_to_the_project_dir_name():
    # Real session files sometimes carry no cwd on any of a day's events; the
    # per-project dir name is the cwd with its separators flattened.
    _write_session([
        {"timestamp": _ts(1, 9, 0), "message": {"role": "user", "content": "hi"}},
    ])
    assert ct.fetch_session_activity(START, END)[0]["project"] == "MyApp"


def test_fetch_session_activity_sorts_across_sessions():
    project_dir = ct.CLAUDE_PROJECTS_DIR / "-Users-x-Projects-MyApp"
    project_dir.mkdir(parents=True)
    for name, hour in (("late.jsonl", 14), ("early.jsonl", 9)):
        path = project_dir / name
        path.write_text(json.dumps(
            {"timestamp": _ts(1, hour), "cwd": f"/Users/x/Projects/{name}",
             "message": {"role": "user", "content": "hi"}}))
        os.utime(path, (END.timestamp(), END.timestamp()))

    # Concurrent sessions have to interleave on one timeline — the whole point of
    # pooling them is that idle gaps are a property of the day, not of a file.
    assert [e["ts"].hour for e in ct.fetch_session_activity(START, END)] == [9, 14]


def test_fetch_session_activity_empty_when_store_absent():
    assert ct.fetch_session_activity(START, END) == []


def test_compact_trims_the_middle():
    out = ct._compact(["X" * 200], max_chars=60)
    assert out.startswith("X")
    assert "trimmed" in out


# --- Machine-started build sessions -----------------------------------------
# A headless agent runs each Claude Code build in a throwaway worktree, and the
# transcript lands in ~/.claude/projects like any session of the user's own.
# Encoded independently of _encode_project_dir here, so a broken encoder cannot
# quietly build a fixture that agrees with itself.
_BUILD_CWD = str(Path.home() / "Projects" / ".wren-builds" / "some-build-92e15ff5")
_BUILD_DIR = _BUILD_CWD.replace("/", "-").replace(".", "-")


def _write_session_in(dir_name: str, cwd: str, name="sess.jsonl") -> None:
    project_dir = ct.CLAUDE_PROJECTS_DIR / dir_name
    project_dir.mkdir(parents=True, exist_ok=True)
    path = project_dir / name
    path.write_text(json.dumps(
        {"timestamp": _ts(1, 10), "cwd": cwd,
         "message": {"role": "user", "content": "hi"}}))
    os.utime(path, (END.timestamp(), END.timestamp()))


def test_project_dir_encoding_matches_a_real_claude_code_folder():
    # The pair the exclusion is built on: every non-alphanumeric character
    # becomes "-", which is why ".wren-builds" contributes a doubled "-".
    assert ct._encode_project_dir(
        "/Users/craigdube/Projects/.wren-builds/"
        "in-session-chat-history-retrieve-and-nav-prior-m-92e15ff5"
    ) == ("-Users-craigdube-Projects--wren-builds-"
          "in-session-chat-history-retrieve-and-nav-prior-m-92e15ff5")


def test_excluded_sessions_prefix_defaults_to_the_build_worktree_root():
    assert ct.excluded_sessions_prefix() == \
        str(Path.home() / "Projects").replace("/", "-") + "--wren-builds"


def test_fetch_claude_sessions_skips_build_worktrees_and_keeps_mine():
    _write_session_in(_BUILD_DIR, _BUILD_CWD)
    _write_session_in("-Users-x-Projects-MyApp", "/Users/x/Projects/MyApp")

    # Both halves in one test: a filter that dropped everything would pass a
    # test that only checked the skip.
    assert [s["project"] for s in ct.fetch_claude_sessions(START, END)] == ["MyApp"]


def test_fetch_session_activity_skips_build_worktrees_and_keeps_mine():
    # The calendar reader matters as much as the learnings one: a 30-minute
    # machine build must not be drawn as 30 minutes of the user's own work.
    _write_session_in(_BUILD_DIR, _BUILD_CWD)
    _write_session_in("-Users-x-Projects-MyApp", "/Users/x/Projects/MyApp")

    assert [e["project"] for e in ct.fetch_session_activity(START, END)] == ["MyApp"]


def test_a_sibling_folder_outside_the_excluded_root_is_kept():
    # ~/Projects/.wren-buildsX is a different folder, not one inside the
    # excluded root, so a bare startswith would wrongly sweep it up.
    sibling_cwd = str(Path.home() / "Projects" / ".wren-buildsX")
    _write_session_in(sibling_cwd.replace("/", "-").replace(".", "-"), sibling_cwd)

    assert [s["project"] for s in ct.fetch_claude_sessions(START, END)] == \
        [".wren-buildsX"]


def test_the_exclusion_follows_the_configured_path(monkeypatch):
    monkeypatch.setenv("SCRIBEJAY_EXCLUDED_SESSIONS_DIR", "/Users/x/Projects/MyApp")
    _write_session_in(_BUILD_DIR, _BUILD_CWD)
    _write_session_in("-Users-x-Projects-MyApp", "/Users/x/Projects/MyApp")

    # The setting moved, so the exclusion moved with it: what the default skips
    # is now kept, and the newly named folder is the one dropped. Without this
    # the default would be the only thing the suite ever exercises.
    assert [s["project"] for s in ct.fetch_claude_sessions(START, END)] == \
        ["some-build-92e15ff5"]
    assert [e["project"] for e in ct.fetch_session_activity(START, END)] == \
        ["some-build-92e15ff5"]


def test_transcript_dirs_resolve_relative_settings_under_the_config_dir(monkeypatch, tmp_path):
    """All three transcript roots are type="path" rows.

    Each is read as a directory the job walks, so a value resolved against the
    working directory returns nothing and looks exactly like a quiet day.
    """
    monkeypatch.setenv("SCRIBEJAY_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "claude-under-config")
    monkeypatch.setenv("CODEX_HOME", "codex-under-config")
    monkeypatch.setenv("SCRIBEJAY_GEMINI_CHATS_DIR", "gemini-under-config")

    assert ct.claude_projects_dir() == tmp_path / "claude-under-config" / "projects"
    assert ct.codex_sessions_dir() == tmp_path / "codex-under-config" / "sessions"
    assert ct.gemini_dir() == tmp_path / "gemini-under-config"


def test_secrets_are_redacted_before_any_model_sees_a_transcript(caplog):
    """Every source passes through _compact, so this is where a pasted or quoted
    key gets stopped. The log says how many, never what."""
    from tests.test_text import FAKE_SECRETS
    secrets = list(FAKE_SECRETS.values())
    _write_session([
        {"timestamp": _ts(1, 10, i), "cwd": "/Users/x/Projects/MyApp",
         "message": {"role": "user" if i % 2 else "assistant", "content": f"key {s} here"}}
        for i, s in enumerate(secrets)
    ])
    logger = logging.getLogger("redaction-test")
    with caplog.at_level(logging.INFO, logger="redaction-test"):
        sessions = ct.fetch_claude_sessions(START, END, logger=logger)

    text = sessions[0]["text"]
    assert all(s not in text for s in secrets)
    assert text.count("[redacted]") == len(secrets)
    assert f"Redacted {len(secrets)} secret(s)" in caplog.text
    assert all(s not in caplog.text for s in secrets)


def test_a_gemini_drop_file_is_redacted_too(tmp_path, monkeypatch):
    from tests.test_text import FAKE_SECRETS
    monkeypatch.setattr(ct, "gemini_dir", lambda: tmp_path)
    (tmp_path / "chat.md").write_text(f"my token {FAKE_SECRETS['github']}")
    [chat] = ct.fetch_gemini_chats({})
    assert FAKE_SECRETS["github"] not in chat["text"]


def _ag(kind, hour, content=None, day=1, **extra):
    return {"type": kind, "created_at": _ts(day, hour), "content": content, **extra}


def _ag_user(text, hour, day=1):
    return _ag("USER_INPUT", hour, f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n"
               "<ADDITIONAL_METADATA>\nlocal time\n</ADDITIONAL_METADATA>", day)


def _write_antigravity(records, name="c1", filename="transcript_full.jsonl",
                       root=0, mtime=None):
    logs = ct.ANTIGRAVITY_DIRS[root] / "brain" / name / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / filename
    path.write_text("\n".join(json.dumps(r) for r in records))
    stamp = END.timestamp() if mtime is None else mtime
    os.utime(path, (stamp, stamp))


def _write_antigravity_index(rows):
    with sqlite3.connect(ct.ANTIGRAVITY_DIRS[0] / "conversation_summaries.db") as conn:
        conn.execute("CREATE TABLE conversation_summaries "
                     "(conversation_id text, title text, workspace_uris text)")
        conn.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?)", rows)
    conn.close()


def test_fetch_antigravity_sessions_keeps_visible_text_and_names_the_project():
    _write_antigravity([
        _ag_user("yesterday's question", 10, day=2),
        _ag_user("Review the app", 9),
        _ag("PLANNER_RESPONSE", 9, None, thinking="hidden thought"),
        _ag("RUN_COMMAND", 9, "tool output"),
        _ag("SYSTEM_MESSAGE", 9, "system notice"),
        _ag("PLANNER_RESPONSE", 10, "Found two bugs"),
    ])
    _write_antigravity_index([("c1", "App Review", '["file:///Users/x/My%20App"]')])

    [session] = ct.fetch_antigravity_sessions(START, END)
    assert session == {
        "project": "My App", "slug": "App Review",
        "started_at": datetime(2024, 6, 1, 9, tzinfo=timezone.utc),
        "text": "User: Review the app\n\nAssistant: Found two bugs",
    }


def test_fetch_antigravity_sessions_skips_helper_agents_quietly(caplog):
    _write_antigravity([_ag("SYSTEM_MESSAGE", 9, "You are auditing"),
                        _ag("PLANNER_RESPONSE", 9, "Audit complete")])
    with caplog.at_level(logging.WARNING):
        assert ct.fetch_antigravity_sessions(START, END, logger=logging.getLogger("ag")) == []
    assert not caplog.records


def test_fetch_antigravity_sessions_uses_the_callers_local_day():
    # 01:30 UTC on June 2 is still the evening of June 1 at UTC-4.
    tz = timezone(timedelta(hours=-4))
    _write_antigravity([_ag_user("evening chat", 1, day=2),
                        _ag("PLANNER_RESPONSE", 1, "ok", day=2)],
                       mtime=END.timestamp() + 7200)
    [session] = ct.fetch_antigravity_sessions(
        datetime(2024, 6, 1, tzinfo=tz), datetime(2024, 6, 1, 23, 59, 59, tzinfo=tz))
    assert session["started_at"].hour == 21


def test_fetch_antigravity_sessions_prefers_the_full_log_and_reads_the_ide_one():
    chat = [_ag_user("hi", 11), _ag("PLANNER_RESPONSE", 11, "the whole answer")]
    _write_antigravity(chat)
    _write_antigravity([_ag_user("hi", 11), _ag("PLANNER_RESPONSE", 11, "cut")],
                       filename="transcript.jsonl")
    _write_antigravity([_ag_user("ide", 8), _ag("PLANNER_RESPONSE", 8, "yes")],
                       name="c2", filename="transcript.jsonl", root=1)
    first, second = ct.fetch_antigravity_sessions(START, END)
    assert first["text"] == "User: ide\n\nAssistant: yes"
    assert second["text"].endswith("the whole answer")


def test_fetch_antigravity_sessions_skips_stale_file():
    _write_antigravity([_ag_user("hi", 9)], mtime=START.timestamp() - 1)
    assert ct.fetch_antigravity_sessions(START, END) == []


def test_antigravity_activity_times_tool_work_but_exposes_only_visible_text():
    _write_antigravity([
        _ag_user("Review the app", 9),
        _ag("GENERIC", 10, "tool output"),
        _ag("PLANNER_RESPONSE", 11, None, thinking="hidden thought"),
        _ag("PLANNER_RESPONSE", 12, "Found two bugs"),
        _ag_user("tomorrow", 9, day=2),
    ])
    _write_antigravity_index([("c1", "App Review", '["file:///Users/x/My%20App"]')])

    events = ct.fetch_antigravity_session_activity(START, END)

    assert [(e["ts"].hour, e["text"]) for e in events] == [
        (9, "User: Review the app"), (10, None), (11, None),
        (12, "Assistant: Found two bugs"),
    ]
    assert {(e["project"], e["slug"], e["session"]) for e in events} == {
        ("My App", "App Review", "c1")}


def test_antigravity_activity_skips_helpers_and_warns_on_undated_records(caplog):
    _write_antigravity([_ag("SYSTEM_MESSAGE", 9, "You are auditing"),
                        _ag("PLANNER_RESPONSE", 9, "done")], name="helper")
    _write_antigravity([_ag_user("hi", 9), {"type": "GENERIC", "content": "x"}])
    with caplog.at_level(logging.WARNING):
        events = ct.fetch_antigravity_session_activity(START, END, logger=logging.getLogger("ag"))
    assert [(e["session"], e["project"]) for e in events] == [("c1", "unknown")]
    assert "1 Antigravity record(s) with no readable time" in caplog.text


def test_fetch_antigravity_sessions_warns_on_private_format_drift(caplog):
    log = logging.getLogger("ag")
    _write_antigravity([_ag("HUMAN_TURN", 9, "hi")], name="renamed")
    _write_antigravity([_ag("USER_INPUT", 9, "no tags")], name="untagged")
    _write_antigravity([_ag_user("hi", 9), _ag("ANSWER", 9, "yes")], name="noreply")
    (ct.ANTIGRAVITY_DIRS[0] / "conversation_summaries.db").write_text("not a database")
    with caplog.at_level(logging.WARNING):
        [session] = ct.fetch_antigravity_sessions(START, END, logger=log)
    assert (session["project"], session["slug"]) == ("unknown", "")
    for expected in ("no user message", "unknown format", "no readable replies",
                     "project names are unreadable"):
        assert expected in caplog.text
