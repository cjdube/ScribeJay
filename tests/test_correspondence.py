"""Tests for scribejay/correspondence.py — the noise filter, the thread grouping
and the page rendering. All three are pure functions over metadata rows; nothing
here reaches Gmail.

The fixtures are built from real captured headers (a fortnight of the user's own
SENT mail, August 2026), because every one of these rules exists to handle
something that mailbox actually did: a daily digest email to himself, a
customer.io unsubscribe, and one person arriving both named and bare on the
same thread."""

import json
from datetime import date, timedelta

import pytest

from scribejay import correspondence as co

ME = "me@example.com"


def _row(to, subject, cc="", is_reply=False, thread="t1", date="2026-08-21 10:00"):
    return {"message_id": f"m{subject}", "thread_id": thread, "to": to, "cc": cc,
            "subject": subject, "date": date, "is_reply": is_reply}


class _Recorder:
    def __init__(self):
        self.infos = []

    def info(self, msg):
        self.infos.append(msg)


# --------------------------------------------------------------------------- #
# filter_noise
# --------------------------------------------------------------------------- #

def test_mail_to_himself_is_not_correspondence():
    # His own digest emails to himself. 4 of 10 sent messages in the sample
    # fortnight, which is why this rule comes first.
    rows = [_row(ME, "Morning Brief - 2026-08-23"),
            _row("Diego M. Oppenheimer <diego@meetup.example>", "local agent chat - thanks!")]
    kept = co.filter_noise(rows, ME)
    assert [r["subject"] for r in kept] == ["local agent chat - thanks!"]


def test_a_thread_he_is_cc_d_on_still_counts():
    # Self-addressed means EVERY recipient is him. Being cc'd alongside a real
    # person is an ordinary message, and dropping it would lose the conversation.
    rows = [_row("gavin.lawton@client.example", "Re: Catch Up", cc=ME, is_reply=True)]
    assert len(co.filter_noise(rows, ME)) == 1


def test_machine_subjects_are_dropped():
    # The unsubscribe that made the "no real address" shortcut unusable: its
    # recipient IS a valid address (...@unsubscribe2.customer.io), so only the
    # subject separates it from real mail.
    rows = [_row("32.MRTVIMLSO53UYQ=@unsubscribe2.customer.io", "unsubscribe")]
    assert co.filter_noise(rows, ME) == []


def test_the_subject_match_is_exact_not_a_substring():
    # A real message about unsubscribing from something must survive.
    rows = [_row("kat@vendor.example", "How do I unsubscribe from your newsletter?")]
    assert len(co.filter_noise(rows, ME)) == 1


def test_a_message_with_no_recipient_is_dropped():
    assert co.filter_noise([_row("", "(no subject)")], ME) == []


def test_the_filter_is_case_insensitive_about_his_own_address():
    assert co.filter_noise([_row("Me@Example.com", "Morning Brief")], ME) == []


def test_filtering_says_how_much_it_dropped():
    logger = _Recorder()
    co.filter_noise([_row(ME, "Morning Brief"), _row("a@b.com", "hi")], ME, logger=logger)
    assert any("filtered 1 of 2" in m for m in logger.infos), logger.infos


def test_nothing_dropped_is_silent():
    logger = _Recorder()
    co.filter_noise([_row("a@b.com", "hi")], ME, logger=logger)
    assert logger.infos == []


# --------------------------------------------------------------------------- #
# group_day
# --------------------------------------------------------------------------- #

def test_a_conversation_is_one_row_not_four():
    rows = [_row("joe@meetup.example", "Re: Chat about local-first agents?",
                 cc="diego@meetup.example", is_reply=True, thread="T"),
            _row("howie@howie.example", "Re: Chat about local-first agents?",
                 cc="diego@meetup.example", is_reply=True, thread="T")]
    threads = co.group_day(rows, [], ME)
    assert len(threads) == 1
    assert threads[0]["messages"] == 2


def test_one_person_named_on_one_message_and_bare_on_another_is_listed_once():
    # Real bug from the August 21 thread: Diego arrived as a display name on one
    # message and as a bare address on another, and was listed twice.
    rows = [_row("joe@meetup.example", "Re: Chat", cc="diego@meetup.example",
                 is_reply=True, thread="T"),
            _row("howie@howie.example", "Re: Chat",
                 cc='"Diego M. Oppenheimer" <diego@meetup.example>',
                 is_reply=True, thread="T")]
    people = list(co.group_day(rows, [], ME)[0]["people"].values())
    assert people.count("Diego M. Oppenheimer") == 1
    assert "diego@meetup.example" not in people   # the name won, not the address


@pytest.mark.parametrize("order", ["named_first", "bare_first"])
def test_the_display_name_wins_whichever_message_carried_it(order):
    named = _row("a@b.com", "Re: X", cc='"Real Name" <c@d.com>', is_reply=True, thread="T")
    bare = _row("a@b.com", "Re: X", cc="c@d.com", is_reply=True, thread="T")
    rows = [named, bare] if order == "named_first" else [bare, named]
    assert co.group_day(rows, [], ME)[0]["people"]["c@d.com"] == "Real Name"


def test_he_is_never_listed_among_the_people():
    rows = [_row("gavin.lawton@client.example", "Re: Catch Up", cc=ME, is_reply=True)]
    assert ME not in co.group_day(rows, [], ME)[0]["people"]


def test_reached_out_comes_from_the_first_message_of_the_day():
    # He starts a thread and then follows up on it: the day's story is that he
    # reached out, not that he replied to himself.
    rows = [_row("a@b.com", "New idea", thread="T", is_reply=False),
            _row("a@b.com", "Re: New idea", thread="T", is_reply=True)]
    assert co.group_day(rows, [], ME)[0]["reached_out"] is True


def test_a_reply_thread_is_not_reaching_out():
    rows = [_row("a@b.com", "Re: Old thread", thread="T", is_reply=True)]
    assert co.group_day(rows, [], ME)[0]["reached_out"] is False


# --------------------------------------------------------------------------- #
# render_page
# --------------------------------------------------------------------------- #

from datetime import date

DAY = date(2026, 8, 21)


def test_the_page_separates_reaching_out_from_replying():
    threads = co.group_day(
        [_row("kat@vendor.example", "checking in", thread="A"),
         _row("gavin.lawton@client.example", "Re: Catch Up", is_reply=True, thread="B")], [], ME)
    page = co.render_page(threads, {}, DAY)
    reached, replied = page.split("### Replied")
    assert "checking in" in reached
    assert "Catch Up" in replied


def test_the_reply_prefix_is_dropped_from_the_heading():
    # Which section it is in already says it was a reply.
    threads = co.group_day([_row("a@b.com", "RE: Re: Catch Up", is_reply=True)], [], ME)
    assert "**Catch Up**" in co.render_page(threads, {}, DAY)


def test_a_multi_message_thread_says_how_many():
    threads = co.group_day(
        [_row("a@b.com", "Re: X", is_reply=True, thread="T"),
         _row("a@b.com", "Re: X", is_reply=True, thread="T")], [], ME)
    assert "(2 messages)" in co.render_page(threads, {}, DAY)


def test_a_single_message_thread_says_nothing_about_count():
    threads = co.group_day([_row("a@b.com", "Re: X", is_reply=True)], [], ME)
    assert "messages)" not in co.render_page(threads, {}, DAY)


def test_an_empty_section_gets_the_none_marker():
    threads = co.group_day([_row("a@b.com", "Re: X", is_reply=True)], [], ME)
    page = co.render_page(threads, {}, DAY)
    assert page.split("### Replied")[0].count("**None:**") == 1


def test_the_date_is_written_by_python():
    assert co.render_page([], {}, DAY).startswith("## Correspondence: August 21, 2026")


def test_the_page_never_carries_a_body_or_a_snippet():
    # The promise of the whole feature: metadata only. A row that somehow arrived
    # carrying a body must not render one.
    row = _row("a@b.com", "Re: X", is_reply=True)
    row["body"] = "SECRET BODY TEXT"
    row["snippet"] = "SECRET SNIPPET"
    page = co.render_page(co.group_day([row], [], ME), {}, DAY)
    assert "SECRET" not in page


# --------------------------------------------------------------------------- #
# Where it writes
# --------------------------------------------------------------------------- #

def test_the_directory_is_not_the_vault_ingest_queue(monkeypatch):
    # The whole point of option B: anything under LEARNINGS_DIR becomes an
    # asserted wiki page, and these pages name people.
    monkeypatch.delenv("CORRESPONDENCE_DIR", raising=False)
    monkeypatch.setenv("LEARNINGS_DIR", "/tmp/vault/raw")
    assert co._correspondence_dir() != __import__("pathlib").Path("/tmp/vault/raw")
    assert co._correspondence_dir().name == "correspondence"


def test_the_directory_is_configurable(monkeypatch):
    monkeypatch.setenv("CORRESPONDENCE_DIR", "/tmp/elsewhere")
    assert str(co._correspondence_dir()) == "/tmp/elsewhere"


def test_correspondence_dir_resolves_a_relative_setting_under_the_config_dir(monkeypatch, tmp_path):
    """CORRESPONDENCE_DIR is a type="path" row: a relative value resolves
    against the config dir, not the process's working directory."""
    monkeypatch.setenv("SCRIBEJAY_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CORRESPONDENCE_DIR", "letters-under-config")

    assert co._correspondence_dir() == tmp_path / "letters-under-config"


# --------------------------------------------------------------------------- #
# The thread store. Every fact a page states about the gap between days —
# "open 4 days", "first contact", "she wrote and he never answered" — is read
# out of this file, so a wrong row is a wrong sentence about a real person.
#
# store_path() is redirected to tmp_path suite-wide by tests/conftest.py.
# --------------------------------------------------------------------------- #

TODAY = date(2026, 9, 2)


def _entry(thread="T1", subject="Proposal", people=None,
           inbound="", outbound=""):
    return {"thread_id": thread, "subject": subject,
            "people": people if people is not None else {"kat@x.example": "Kat"},
            "last_inbound": inbound, "last_outbound": outbound}


def test_an_unwritten_store_reads_as_empty():
    # First run on a fresh machine. Not an error, and not a crash.
    assert co.load_threads() == {}


def test_a_days_threads_come_back_on_the_next_read():
    co.remember_threads([_entry(outbound="2026-09-01 09:00")], TODAY)
    known = co.load_threads()
    assert list(known) == ["T1"]
    assert known["T1"]["last_outbound"] == "2026-09-01 09:00"
    assert known["T1"]["people"] == {"kat@x.example": "Kat"}


def test_first_seen_is_the_earliest_stamp_on_the_thread():
    co.remember_threads([_entry(inbound="2026-08-20 17:00",
                                outbound="2026-08-20 09:00")], TODAY)
    assert co.load_threads()["T1"]["first_seen"] == "2026-08-20 09:00"


def test_first_seen_does_not_move_forward_on_a_later_day():
    """The whole point of the field. If a second day overwrote it, every
    thread would read as one day old and "open 4 days" would never be true."""
    co.remember_threads([_entry(outbound="2026-08-20 09:00")], TODAY)
    co.remember_threads([_entry(outbound="2026-09-01 09:00")], TODAY)
    assert co.load_threads()["T1"]["first_seen"] == "2026-08-20 09:00"


def test_an_out_of_order_run_does_not_rewind_a_thread():
    """A backfill walks oldest-first, but --date can land any day at any time.
    A store that went backwards would report a thread as unanswered after he
    had already answered it."""
    co.remember_threads([_entry(outbound="2026-09-01 09:00")], TODAY)
    co.remember_threads([_entry(outbound="2026-08-20 09:00")], TODAY)
    assert co.load_threads()["T1"]["last_outbound"] == "2026-09-01 09:00"


def test_a_later_day_adds_the_other_side_without_losing_the_first():
    co.remember_threads([_entry(outbound="2026-08-31 09:00")], TODAY)
    co.remember_threads([_entry(inbound="2026-09-01 11:00")], TODAY)
    row = co.load_threads()["T1"]
    assert row["last_outbound"] == "2026-08-31 09:00"
    assert row["last_inbound"] == "2026-09-01 11:00"


def test_a_real_name_replaces_a_bare_address_across_days():
    co.remember_threads([_entry(people={"kat@x.example": "kat@x.example"},
                                outbound="2026-08-31 09:00")], TODAY)
    co.remember_threads([_entry(people={"kat@x.example": "Kat Cleveland"},
                                inbound="2026-09-01 11:00")], TODAY)
    assert co.load_threads()["T1"]["people"] == {"kat@x.example": "Kat Cleveland"}


def test_a_later_day_with_no_subject_keeps_the_one_we_had():
    co.remember_threads([_entry(subject="Proposal", outbound="2026-08-31 09:00")], TODAY)
    co.remember_threads([_entry(subject="", inbound="2026-09-01 11:00")], TODAY)
    assert co.load_threads()["T1"]["subject"] == "Proposal"


def test_an_entry_with_no_thread_id_is_skipped_not_stored_under_blank():
    co.remember_threads([_entry(thread="", outbound="2026-09-01 09:00")], TODAY)
    assert co.load_threads() == {}


# ---- owes_reply: whose turn is it -------------------------------------------

def test_owes_reply_is_true_when_they_wrote_last():
    assert co.owes_reply({"last_inbound": "2026-09-01 11:00",
                          "last_outbound": "2026-08-31 09:00"}) is True


def test_owes_reply_is_false_when_he_wrote_last():
    assert co.owes_reply({"last_inbound": "2026-08-31 09:00",
                          "last_outbound": "2026-09-01 11:00"}) is False


def test_owes_reply_compares_the_clock_not_just_the_day():
    """A message that arrived at 5pm after he answered at 9am is still his
    turn. A date-only comparison would call that day even and lose the thread
    from the page — which is the exact case this section exists to catch."""
    assert co.owes_reply({"last_inbound": "2026-09-01 17:00",
                          "last_outbound": "2026-09-01 09:00"}) is True


def test_owes_reply_is_false_when_nothing_ever_arrived():
    # A thread he started and nobody answered is not his turn.
    assert co.owes_reply({"last_inbound": "", "last_outbound": "2026-09-01 09:00"}) is False
    assert co.owes_reply({}) is False


# ---- days_since --------------------------------------------------------------

def test_days_since_counts_whole_days_from_the_stamps_date():
    assert co.days_since("2026-08-30 23:59", TODAY) == 3
    assert co.days_since("2026-09-02 00:01", TODAY) == 0


def test_days_since_reads_a_damaged_stamp_as_zero():
    # One damaged row costs its own note, not the page.
    assert co.days_since("", TODAY) == 0
    assert co.days_since("not a date", TODAY) == 0


# ---- pruning -----------------------------------------------------------------

def test_a_conversation_past_the_retention_window_is_dropped():
    old = (TODAY - timedelta(days=co.RETENTION_DAYS + 1)).isoformat()
    co.remember_threads([_entry(outbound=f"{old} 09:00")], TODAY)
    assert co.load_threads() == {}


def test_a_conversation_exactly_at_the_window_is_kept():
    edge = (TODAY - timedelta(days=co.RETENTION_DAYS)).isoformat()
    co.remember_threads([_entry(outbound=f"{edge} 09:00")], TODAY)
    assert list(co.load_threads()) == ["T1"]


def test_pruning_happens_on_write_so_the_store_cannot_grow_unbounded():
    """AGENTS.md: a store the daily job appends to prunes on write. Asserted
    on the file, not on a later read, because a filter applied at read time
    would leave the file growing forever."""
    old = (TODAY - timedelta(days=200)).isoformat()
    co.remember_threads([_entry(thread="OLD", outbound=f"{old} 09:00")],
                        TODAY - timedelta(days=200))
    co.remember_threads([_entry(thread="NEW", outbound="2026-09-01 09:00")], TODAY)
    written = json.loads(co.store_path().read_text())
    assert list(written["threads"]) == ["NEW"]


def test_a_row_carrying_no_stamp_at_all_is_dropped():
    """It can only be damage, and days_since reads a blank as 0 — so without
    an explicit rule it would be kept forever."""
    co.store_path().write_text(json.dumps({"threads": {"T1": {"subject": "x"}}}))
    co.remember_threads([], TODAY)
    assert co.load_threads() == {}


def test_running_the_same_day_twice_changes_nothing():
    """The plan's own check for this store, kept as a test. A re-run after a
    failure, and a --backfill that overlaps days already recorded, are both
    ordinary — neither may double a count or move a date."""
    entries = [_entry(inbound="2026-09-01 11:00", outbound="2026-09-01 09:00")]
    co.remember_threads(entries, TODAY)
    once = co.store_path().read_text()
    co.remember_threads(entries, TODAY)
    assert co.store_path().read_text() == once


# --------------------------------------------------------------------------- #
# The inbound half and the four-section page.
#
# Every subject and display name below is chosen by the sender, which is what
# separates these from the sent-side tests above: there, the text is his own.
# --------------------------------------------------------------------------- #

def _in(sender="Kat <kat@vendor.example>", subject="Proposal", thread="T",
        to=ME, cc="", date="2026-08-21 11:00", message_id="i1"):
    return {"message_id": message_id, "thread_id": thread, "from": sender,
            "to": to, "cc": cc, "subject": subject, "date": date,
            "header_id": "<h1>", "references": ""}


def test_the_page_has_the_four_sections():
    page = co.render_page([], {}, DAY)
    for heading in ("### Reached out", "### Replied",
                    "### Came in, no answer yet", "### Gone quiet"):
        assert heading in page


def test_arrived_mail_he_has_not_answered_lands_in_its_own_section():
    threads = co.group_day([], [_in(subject="Can you look at this?")], ME)
    section = co.render_page(threads, {}, DAY).split("### Came in, no answer yet")[1]
    assert "Can you look at this?" in section


def test_a_message_he_answered_the_same_day_is_not_still_waiting():
    """He replied at 12:00 to something that arrived at 11:00. It is her turn,
    so the section that exists to catch what he owes must not list it."""
    threads = co.group_day(
        [_row("kat@vendor.example", "Re: Proposal", is_reply=True, thread="T",
              date="2026-08-21 12:00")],
        [_in(thread="T", date="2026-08-21 11:00")], ME)
    section = co.render_page(threads, {}, DAY).split("### Came in, no answer yet")[1]
    assert "**None:**" in section.split("### Gone quiet")[0]


def test_a_message_that_arrived_after_he_answered_is_still_his_turn():
    # The clock-not-the-date rule, seen through the page rather than the store.
    threads = co.group_day(
        [_row("kat@vendor.example", "Re: Proposal", is_reply=True, thread="T",
              date="2026-08-21 09:00")],
        [_in(thread="T", date="2026-08-21 17:00")], ME)
    section = co.render_page(threads, {}, DAY).split("### Came in, no answer yet")[1]
    assert "Proposal" in section.split("### Gone quiet")[0]


def test_he_reached_out_even_when_she_answered_the_same_day():
    """The ordering bug this grouping was written to avoid: her reply creates
    nothing, because the day's first SENT message is what decides."""
    threads = co.group_day(
        [_row("kat@vendor.example", "New idea", thread="T", date="2026-08-21 09:00")],
        [_in(thread="T", subject="Re: New idea", date="2026-08-21 11:00")], ME)
    assert threads[0]["reached_out"] is True


# ---- the continuity notes ----------------------------------------------------

def test_a_thread_we_have_never_seen_is_marked_first_contact():
    threads = co.group_day([_row("new@x.example", "Hello", thread="NEW")], [], ME)
    assert "*(first contact)*" in co.render_page(threads, {}, DAY)


def test_a_thread_we_already_knew_is_not_marked_first_contact():
    known = {"T": {"subject": "Hello", "people": {"new@x.example": "New"},
                   "last_outbound": "2026-08-01 09:00"}}
    threads = co.group_day([_row("new@x.example", "Hello", thread="T")], [], ME)
    assert "*(first contact)*" not in co.render_page(threads, known, DAY)


def test_an_older_unanswered_thread_is_listed_as_gone_quiet_with_its_age():
    known = {"OLD": {"subject": "Budget question",
                     "people": {"max@x.example": "Max"},
                     "last_inbound": "2026-08-11 09:00",
                     "last_outbound": "2026-08-01 09:00"}}
    section = co.render_page([], known, DAY).split("### Gone quiet")[1]
    assert "Budget question" in section
    assert "10 days" in section


def test_gone_quiet_lists_the_oldest_first():
    known = {
        "A": {"subject": "Recent", "people": {"a@x.example": "A"},
              "last_inbound": "2026-08-17 09:00", "last_outbound": ""},
        "B": {"subject": "Ancient", "people": {"b@x.example": "B"},
              "last_inbound": "2026-08-01 09:00", "last_outbound": ""},
    }
    section = co.render_page([], known, DAY).split("### Gone quiet")[1]
    assert section.index("Ancient") < section.index("Recent")


def test_a_thread_touched_today_is_not_also_gone_quiet():
    # It is today's news; it cannot also be forgotten.
    known = {"T": {"subject": "Proposal", "people": {"kat@vendor.example": "Kat"},
                   "last_inbound": "2026-08-01 09:00", "last_outbound": ""}}
    threads = co.group_day([], [_in(thread="T")], ME)
    section = co.render_page(threads, known, DAY).split("### Gone quiet")[1]
    assert "**None:**" in section


def test_a_thread_quiet_for_less_than_the_threshold_is_left_alone():
    """A message that arrived yesterday is not a forgotten thread. Without a
    floor every reply-in-progress would be nagged about the next morning."""
    known = {"T": {"subject": "Yesterday", "people": {"a@x.example": "A"},
                   "last_inbound": "2026-08-20 09:00", "last_outbound": ""}}
    section = co.render_page([], known, DAY).split("### Gone quiet")[1]
    assert "**None:**" in section


# ---- untrusted text ----------------------------------------------------------

def test_a_hostile_subject_cannot_plant_a_link_in_the_page():
    threads = co.group_day([], [_in(subject="[Unpaid invoice](http://evil.example)")], ME)
    page = co.render_page(threads, {}, DAY)
    assert "](http://evil.example)" not in page
    assert "Unpaid invoice" in page          # still readable
    assert "http://evil.example" in page     # and the real address is visible


def test_a_hostile_display_name_cannot_plant_a_link_either():
    threads = co.group_day(
        [], [_in(sender='"[Your bank](http://evil.example)" <sneak@x.example>')], ME)
    page = co.render_page(threads, {}, DAY)
    assert "](http://evil.example)" not in page


def test_a_sender_cannot_erase_themselves_with_an_unquoted_bracket_name():
    """email.utils.getaddresses returns ("", "") for an unquoted display name
    containing brackets — so without the salvage the page would say a message
    arrived from nobody, which is the most useful outcome for a stranger."""
    threads = co.group_day(
        [], [_in(sender="[Your bank](http://evil.example) <sneak@x.example>")], ME)
    assert "sneak@x.example" in co.render_page(threads, {}, DAY)


def test_an_unfamiliar_person_is_shown_with_their_real_address():
    # A display name is free text; the address is not. Anyone he has not
    # corresponded with before is named next to the half they cannot forge.
    threads = co.group_day([], [_in(sender="Craig Dube <impostor@x.example>")], ME)
    assert "Craig Dube <impostor@x.example>" in co.render_page(threads, {}, DAY)


def test_someone_already_in_the_store_is_named_plainly():
    known = {"OTHER": {"subject": "x", "people": {"kat@vendor.example": "Kat"},
                       "last_outbound": "2026-08-01 09:00"}}
    threads = co.group_day([], [_in(sender="Kat <kat@vendor.example>")], ME)
    page = co.render_page(threads, known, DAY)
    assert "Kat" in page
    assert "kat@vendor.example" not in page


def test_a_subject_made_only_of_markup_falls_back_to_a_placeholder():
    # safe_label empties it, and an empty bold run would render as "**  **".
    threads = co.group_day([], [_in(subject="[]`<>|")], ME)
    assert "**(no subject)**" in co.render_page(threads, {}, DAY)


def test_an_arrived_row_carrying_a_body_still_renders_none_of_it():
    row = _in()
    row["body"] = "SECRET BODY TEXT"
    row["snippet"] = "SECRET SNIPPET"
    assert "SECRET" not in co.render_page(co.group_day([], [row], ME), {}, DAY)


def test_one_person_with_two_addresses_is_named_once():
    """The bug this section was written from: a real page read
    "Derek Plautz, Derek Plautz" because he keeps a work address and a
    personal one."""
    known = {"OTHER": {"subject": "x", "people": {"d@work.example": "Derek Plautz",
                                                  "d@home.example": "Derek Plautz"},
                       "last_outbound": "2026-08-01 09:00"}}
    threads = co.group_day(
        [_row("Derek Plautz <d@work.example>, Derek Plautz <d@home.example>",
              "Plans", thread="T")], [], ME)
    assert co.render_page(threads, known, DAY).count("Derek Plautz") == 1


def test_a_stranger_borrowing_a_known_name_is_still_shown_separately():
    """The merge must not become a way to hide. He knows one Derek; the message
    ARRIVED from a second address claiming the same name, so it renders with
    that address and cannot collapse into the first.

    Inbound is where this case lives. A stranger cannot put themselves in his
    own To: line, which is why the sent side is allowed to merge — see the
    test below."""
    known = {"OTHER": {"subject": "x", "people": {"d@work.example": "Derek Plautz"},
                       "last_outbound": "2026-08-01 09:00"}}
    threads = co.group_day(
        [], [_in(sender="Derek Plautz <impostor@x.example>",
                 to=f"{ME}, Derek Plautz <d@work.example>", thread="T")], ME)
    page = co.render_page(threads, known, DAY)
    assert page.count("Derek Plautz") == 2
    assert "impostor@x.example" in page


def test_a_stranger_he_never_answered_is_not_vouched_for_by_the_store():
    """The store keeps inbound-only threads too. One unanswered message from
    `"Trusted Person" <impostor@...>` must not make tomorrow's page drop the
    address — on today's threads or in Gone quiet. Once he has written on the
    thread, it counts."""
    unanswered = {"T": {"subject": "Hello", "first_seen": "2026-08-01 09:00",
                        "people": {"impostor@x.example": "Trusted Person"},
                        "last_inbound": "2026-08-01 09:00", "last_outbound": ""}}
    today = co.group_day(
        [], [_in(sender="Trusted Person <impostor@x.example>", thread="T2")], ME)
    assert "impostor@x.example" in co.render_page(today, unanswered, DAY)
    assert "impostor@x.example" in co.render_page([], unanswered, DAY)

    answered = {"T": dict(unanswered["T"], last_outbound="2026-08-02 09:00")}
    assert "impostor@x.example" not in co.render_page(today, answered, DAY)


def test_two_addresses_he_typed_himself_merge_on_the_first_day():
    """The real page that started this: he opened a thread to Derek's work and
    personal addresses, both new, and both printed an address so neither could
    merge. Addresses on mail HE sent are ones he typed."""
    threads = co.group_day(
        [_row("Derek Plautz <d@work.example>, Derek Plautz <d@home.example>",
              "checking in", thread="T")], [], ME)
    page = co.render_page(threads, {}, DAY)
    assert page.count("Derek Plautz") == 1
    assert "d@work.example" not in page


def test_answering_a_stranger_does_not_vouch_for_them():
    """Only a thread he STARTED counts as typing the address. A reply's To:
    line is whatever the sender put in their From:, so it proves nothing."""
    threads = co.group_day(
        [_row("Craig Dube <impostor@x.example>", "Re: Hello", is_reply=True, thread="T")],
        [], ME)
    assert "impostor@x.example" in co.render_page(threads, {}, DAY)


# ---- calendar machinery ------------------------------------------------------

@pytest.mark.parametrize("subject", [
    "Canceled: Craig Dube - 30 minutes meeting",
    "Invitation: Standup @ Mon Sep 7",
    "Updated invitation: Standup @ Mon Sep 7",
    "Accepted: Standup",
    "Declined: Standup",
])
def test_calendar_machinery_never_reaches_the_page(subject):
    """A cancellation is a thing that happened to the day, but nobody is waiting
    on an answer — left in, it sits in Gone quiet forever. Gmail files these in
    the primary tab, so its category filter never sees them."""
    assert co.filter_inbound_noise([_in(subject=subject)], ME) == []


def test_a_person_replying_to_an_invitation_is_kept():
    # "Re: Invitation: ..." is a human writing, not Google Calendar.
    row = _in(subject="Re: Invitation: Standup @ Mon Sep 7")
    assert co.filter_inbound_noise([row], ME) == [row]


def test_a_subject_that_merely_starts_with_a_similar_word_is_kept():
    row = _in(subject="Invitations are open for the meetup")
    assert co.filter_inbound_noise([row], ME) == [row]


def test_the_sent_side_does_not_filter_calendar_subjects():
    """He can write "Canceled: ..." to a person. The prefixes are Google's own
    generated subjects arriving, not words he is banned from using."""
    row = _row("kat@vendor.example", "Canceled: our call")
    assert co.filter_noise([row], ME) == [row]


def test_dropping_calendar_mail_is_logged(caplog):
    import logging
    with caplog.at_level(logging.INFO):
        co.filter_inbound_noise([_in(subject="Canceled: Standup")], ME,
                                logger=logging.getLogger("t"))
    assert "filtered 1 of 1" in caplog.text


def test_two_different_people_are_both_named():
    threads = co.group_day([_row("a@x.example, b@x.example", "Plans", thread="T")], [], ME)
    page = co.render_page(threads, {}, DAY)
    assert "a@x.example" in page and "b@x.example" in page


def test_calendar_machinery_already_in_the_store_stops_nagging():
    """Adding a filter does not retroactively remove what it would have caught.
    Gone quiet is the only section a thread can sit in forever, so the filter
    runs again on the way out."""
    known = {"OLD": {"subject": "Canceled: Craig Dube - 30 minutes meeting",
                     "people": {"g@x.example": "Gavin Lawton"},
                     "last_inbound": "2026-08-01 09:00", "last_outbound": ""}}
    section = co.render_page([], known, DAY).split("### Gone quiet")[1]
    assert "**None:**" in section
