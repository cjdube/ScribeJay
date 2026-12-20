"""Tests for `scribejay settings` — the form and the server in front of it.

The security rules are the reason this file is long. A loopback port is not
automatically safe: any page the user has open can POST to 127.0.0.1, and a
hostile DNS name pointed at 127.0.0.1 makes that page's own origin *be* this
server. So the four guards — bind, token, Host, Origin — are tested as rules,
against `check_request`, rather than through a socket. No test in this file
opens one, and none starts a thread.

The other half is the promise the form makes about credentials: a secret is
write-only. It renders as `set` or `not set`, a blank field means "leave it
alone", and no value ever reaches the page or the server's own output.
"""

import pytest

from scribejay.cli import settings_form, settings_server
from scribejay.core import config, schema, secrets

SENTINEL = "sk-do-not-print-me-0123456789"


@pytest.fixture
def session():
    s = settings_server.Session(idle_timeout=900)
    s.expected_host = "127.0.0.1:54321"
    return s


def headers(**kwargs) -> dict:
    base = {"Host": "127.0.0.1:54321"}
    base.update({k.replace("_", "-").title(): v for k, v in kwargs.items()})
    return base


# ---- the four guards ---------------------------------------------------------

def test_get_without_a_token_is_401(session):
    status, reason = settings_server.check_request("GET", headers(), {}, {}, session)
    assert status == 401
    assert "token" in reason


def test_get_with_the_token_in_the_url_is_allowed(session):
    status, _ = settings_server.check_request(
        "GET", headers(), {"t": session.token}, {}, session)
    assert status == 200


def test_get_with_the_token_in_a_cookie_is_allowed(session):
    status, _ = settings_server.check_request(
        "GET", headers(cookie=f"scribejay={session.token}"), {}, {}, session)
    assert status == 200


def test_a_wrong_token_is_401(session):
    status, _ = settings_server.check_request(
        "GET", headers(), {"t": "not-the-token"}, {}, session)
    assert status == 401


def test_a_foreign_host_header_is_refused_before_the_token_is_read(session):
    """DNS rebinding: a hostile name resolved to 127.0.0.1 arrives with its own
    hostname in Host. It is refused here — with a valid token in hand — because
    the Host check runs first and does not care what else the request carries."""
    status, reason = settings_server.check_request(
        "GET", {"Host": "evil.example.com:54321"}, {"t": session.token}, {}, session)
    assert status == 403
    assert "Host" in reason


def test_a_foreign_host_is_refused_on_post_too(session):
    status, _ = settings_server.check_request(
        "POST", {"Host": "evil.example.com:54321"}, {}, {"csrf": session.token}, session)
    assert status == 403


def test_post_from_another_origin_is_refused(session):
    status, reason = settings_server.check_request(
        "POST", headers(origin="http://evil.example.com"), {},
        {"csrf": session.token}, session)
    assert status == 403
    assert "Origin" in reason


def test_an_origin_of_null_is_still_refused(session):
    """`null` is what a sandboxed frame and a file:// page send. It is not this
    server's origin, so it stays refused — see the header test below for the
    reason the form's own Save button was sending it."""
    status, reason = settings_server.check_request(
        "POST", headers(origin="null"), {}, {"csrf": session.token}, session)
    assert status == 403
    assert "Origin" in reason


def test_the_page_does_not_send_a_no_referrer_policy():
    """`Referrer-Policy: no-referrer` breaks the Origin check above.

    Per Fetch, a non-CORS POST made under "no-referrer" serializes its Origin
    header as `null` — so the settings form's own Save button 403'd with
    "unexpected Origin: 'null'", reproduced in a real browser. "same-origin"
    keeps the protection that mattered (the URL carries the session token, and
    this stops it reaching any other origin) while letting the browser name
    itself on the POST.

    Asserted against the source because the header is written inside a handler
    class that only exists per-request, and a live request would need the
    background thread tests/conftest.py forbids.
    """
    from pathlib import Path

    source = Path(settings_server.__file__).read_text()
    assert '"Referrer-Policy", "same-origin"' in source
    assert '"Referrer-Policy", "no-referrer"' not in source


def test_post_without_the_csrf_token_is_refused(session):
    status, reason = settings_server.check_request(
        "POST", headers(origin="http://127.0.0.1:54321"), {}, {}, session)
    assert status == 403
    assert "CSRF" in reason


def test_post_with_the_right_origin_and_token_is_allowed(session):
    status, _ = settings_server.check_request(
        "POST", headers(origin="http://127.0.0.1:54321"), {},
        {"csrf": session.token}, session)
    assert status == 200


def test_a_post_cookie_is_not_enough_on_its_own(session):
    """SameSite=Strict is the browser's promise, not ours. The form token is
    the check that does not depend on the browser keeping it."""
    status, _ = settings_server.check_request(
        "POST", headers(cookie=f"scribejay={session.token}"), {}, {}, session)
    assert status == 403


def test_the_token_is_long_enough_to_be_unguessable(session):
    assert len(session.token) >= 32


# ---- the body cap -------------------------------------------------------------
#
# This runs before the guards above, because the CSRF token lives inside the
# body. So it is the one thing an unauthenticated caller can make this process
# do, and it has to hold on its own.

def test_an_ordinary_form_body_is_allowed():
    status, length = settings_server.check_body_length({"Content-Length": "4096"})
    assert (status, length) == (200, 4096)


def test_a_missing_content_length_reads_nothing():
    status, length = settings_server.check_body_length({})
    assert (status, length) == (200, 0)


def test_an_oversized_body_is_refused():
    status, _ = settings_server.check_body_length(
        {"Content-Length": str(settings_server.MAX_BODY_BYTES + 1)})
    assert status == 413


def test_a_body_exactly_at_the_cap_is_allowed():
    at_cap = settings_server.MAX_BODY_BYTES
    status, length = settings_server.check_body_length({"Content-Length": str(at_cap)})
    assert (status, length) == (200, at_cap)


def test_a_negative_content_length_is_refused():
    """The cap has to check BOTH ends. -1 is not greater than MAX_BODY_BYTES,
    so a `> MAX` test passes it straight through to rfile.read(-1) — which
    reads to EOF, no bound at all. 8MB against a 1MB cap was reproducible."""
    status, length = settings_server.check_body_length({"Content-Length": "-1"})
    assert status == 413
    assert length == 0


def test_a_non_numeric_content_length_is_refused_not_raised():
    """int('abc') inside do_POST raises, and socketserver answers that by
    printing a traceback into the terminal the user launched from."""
    status, _ = settings_server.check_body_length({"Content-Length": "abc"})
    assert status == 400


def test_the_server_does_not_log_request_lines():
    """The default BaseHTTPRequestHandler access log prints the request line,
    and a GET carries the token in its query string — straight into whatever
    terminal the user launched from."""
    handler = settings_server.make_handler(settings_server.Session(1))
    assert handler.log_message is not settings_server.http.server \
        .BaseHTTPRequestHandler.log_message


# ---- idle timeout -------------------------------------------------------------

def test_the_session_expires_and_a_touch_resets_it(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(settings_server.time, "monotonic", lambda: clock["now"])

    s = settings_server.Session(idle_timeout=60)
    clock["now"] = 1059.0
    assert not s.expired

    s.touch()
    clock["now"] = 1100.0
    assert not s.expired

    clock["now"] = 1200.0
    assert s.expired


# ---- secrets are write-only ----------------------------------------------------

def test_no_secret_value_reaches_the_rendered_page(monkeypatch):
    monkeypatch.setattr(secrets, "get", lambda name: SENTINEL)
    page = settings_form.render("token-123")

    assert SENTINEL not in page
    # And it does say the credential exists, so a user can tell.
    assert "set" in page


def test_a_secret_renders_as_a_state_not_a_value(monkeypatch):
    monkeypatch.setattr(secrets, "get", lambda name: SENTINEL)
    field = settings_form._field(schema.get("STRAVA_CLIENT_SECRET"))

    assert SENTINEL not in field
    assert 'type="password"' in field
    assert "leave blank to keep it" in field


def test_a_blank_secret_field_leaves_the_stored_one_alone(monkeypatch):
    written = []
    monkeypatch.setattr(secrets, "set", lambda k, v: written.append(k) or True)

    settings_form.apply({"STRAVA_CLIENT_SECRET": "", "TIMEZONE": "America/New_York"})

    assert written == []


def test_a_filled_secret_field_goes_to_the_keychain(monkeypatch):
    written = {}
    monkeypatch.setattr(secrets, "set", lambda k, v: written.setdefault(k, v) or True)

    saved, errors = settings_form.apply({"STRAVA_CLIENT_SECRET": SENTINEL})

    assert written == {"STRAVA_CLIENT_SECRET": SENTINEL}
    assert not errors
    assert not any(SENTINEL in line for line in saved)


def test_a_secret_never_reaches_the_settings_file(monkeypatch):
    monkeypatch.setattr(secrets, "set", lambda k, v: True)
    settings_form.apply({"STRAVA_CLIENT_SECRET": SENTINEL})

    assert SENTINEL not in config.config_path().read_text()


def test_a_keychain_refusal_is_reported_not_swallowed(monkeypatch):
    monkeypatch.setattr(secrets, "set", lambda k, v: False)
    _, errors = settings_form.apply({"STRAVA_CLIENT_SECRET": SENTINEL})
    assert errors and "Keychain" in errors[0]


# ---- validation ----------------------------------------------------------------

def test_a_bad_number_is_refused(tmp_path):
    _, errors = settings_form.apply({"OLLAMA_NUM_CTX": "eight thousand"})
    assert errors and "not a number" in errors[0]


def test_a_bad_choice_is_refused():
    _, errors = settings_form.apply({"SCRIBEJAY_LLM_BACKEND": "gpt5"})
    assert errors and "not one of" in errors[0]


def test_a_bad_timezone_is_refused():
    _, errors = settings_form.apply({"TIMEZONE": "Mars/Olympus_Mons"})
    assert errors and "IANA" in errors[0]


def test_a_folder_that_does_not_exist_is_refused(tmp_path):
    _, errors = settings_form.apply({"LEARNINGS_DIR": str(tmp_path / "nope")})
    assert errors and "not a folder that exists" in errors[0]


def test_a_folder_that_exists_is_accepted(tmp_path):
    target = tmp_path / "journal"
    target.mkdir()
    saved, errors = settings_form.apply({"LEARNINGS_DIR": str(target)})
    assert not errors
    # Read the document, not config.getenv: the suite pins LEARNINGS_DIR in the
    # environment (tests/conftest.py keeps every task off the real vault), and
    # the environment is the top resolution layer.
    assert config.CONFIG["output"]["learnings_dir"] == str(target)


def test_a_symlink_is_stored_resolved(tmp_path):
    """A path setting decides where an unattended job writes. An indirection
    the user cannot see in the form has no business surviving into the file."""
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)

    settings_form.apply({"LEARNINGS_DIR": str(link)})

    assert config.CONFIG["output"]["learnings_dir"] == str(real.resolve())


def test_a_symlink_into_a_forbidden_directory_is_refused(tmp_path, monkeypatch):
    forbidden = tmp_path / "LaunchAgents"
    forbidden.mkdir()
    monkeypatch.setattr(settings_form, "FORBIDDEN_ROOTS", (forbidden,))

    link = tmp_path / "journal"
    link.symlink_to(forbidden)

    _, errors = settings_form.apply({"LEARNINGS_DIR": str(link)})
    assert errors and "will not write to" in errors[0]


def test_a_folder_inside_a_protected_location_is_named(tmp_path, monkeypatch):
    documents = tmp_path.resolve() / "Documents"
    monkeypatch.setattr(settings_form, "PROTECTED_ROOTS",
                        {documents: "~/Documents"})

    assert settings_form.protected_folder(str(documents)) == "~/Documents"
    assert settings_form.protected_folder(str(documents / "a" / "b")) == "~/Documents"
    assert settings_form.protected_folder(str(tmp_path / "ScribeJay")) == ""


def test_a_symlink_into_a_protected_location_is_named(tmp_path, monkeypatch):
    documents = tmp_path.resolve() / "Documents"
    documents.mkdir()
    monkeypatch.setattr(settings_form, "PROTECTED_ROOTS",
                        {documents: "~/Documents"})
    link = tmp_path / "journal"
    link.symlink_to(documents)

    assert settings_form.protected_folder(str(link)) == "~/Documents"


def test_an_empty_value_clears_back_to_the_default():
    settings_form.apply({"OLLAMA_MODEL": "llama9"})
    assert config.getenv("OLLAMA_MODEL") == "llama9"

    settings_form.apply({"OLLAMA_MODEL": ""})
    assert config.getenv("OLLAMA_MODEL") == schema.default_for("OLLAMA_MODEL")


def test_nothing_is_written_when_any_field_is_invalid():
    """Half-applying is the worst outcome available: the user reads an error,
    assumes nothing happened, and a 3:30 job runs against a setting they
    thought they had abandoned."""
    settings_form.apply({"OLLAMA_MODEL": "keepme"})

    saved, errors = settings_form.apply(
        {"OLLAMA_MODEL": "changed", "OLLAMA_NUM_CTX": "not a number"})

    assert errors and not saved
    assert config.getenv("OLLAMA_MODEL") == "keepme"


def test_a_settings_file_that_did_not_load_is_not_saved_over():
    path = config.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    config.reload()

    saved, errors = settings_form.apply({"OLLAMA_MODEL": "changed"})

    assert not saved and "not saving" in errors[0]
    assert path.read_text() == "{not json"


# ---- the form is built from the tables ------------------------------------------

def test_every_non_secret_setting_gets_a_field():
    page = settings_form.render("t")
    for setting in schema.SETTINGS:
        assert f'name="{setting.key}"' in page, f"{setting.key} has no form field"


def test_groups_cover_every_schema_feature():
    covered = {g.name for g in settings_form.groups()}
    assert covered == set(schema.FEATURES)


def test_the_google_group_carries_all_three_features_it_governs():
    """One OAuth client, three things a user may accept or decline separately —
    somebody may want the YouTube journal without ScribeJay recolouring their
    work calendar."""
    google = next(g for g in settings_form.groups() if g.name == "google")
    assert {f.name for f in google.features} == {"google_calendar", "gmail", "youtube"}


def test_a_feature_test_button_exists_for_every_feature():
    page = settings_form.render("t")
    from scribejay.core import features
    for name in features.NAMES:
        assert f'data-feature="{name}"' in page


def test_test_feature_reports_a_source_error_rather_than_raising(monkeypatch):
    from scribejay.sources import strava
    monkeypatch.setattr(strava, "fetch_strava",
                        lambda *a, **k: {"error": "no refresh token"})
    assert "no refresh token" in settings_form.test_feature("strava")


def test_test_feature_counts_rows(monkeypatch):
    from scribejay.sources import strava
    monkeypatch.setattr(strava, "fetch_strava",
                        lambda *a, **k: {"activities": [1, 2, 3]})
    assert "3 row(s)" in settings_form.test_feature("strava")


def test_test_feature_counts_sessions_not_events(monkeypatch):
    from scribejay.sources import transcripts
    events = [{"session": "a"}] * 5 + [{"session": "b"}] * 3
    monkeypatch.setattr(transcripts, "fetch_session_activity", lambda *a, **k: events)
    assert settings_form.test_feature("transcripts").startswith("2 session(s)")


# ---- the tab rail -------------------------------------------------------------
# The rail is generated from `groups()`, so what is tested here is that the
# three halves stay in step: a radio, a label that points at it, a panel it
# reveals, and a CSS rule that does the revealing. A tab missing any one of
# those looks fine and does nothing.

def test_every_group_has_a_radio_a_label_a_panel_and_a_rule():
    page = settings_form.render("t")
    for group in settings_form.groups():
        assert f'id="t-{group.slug}"' in page, f"{group.slug} has no radio"
        assert f'for="t-{group.slug}"' in page, f"{group.slug} has no rail label"
        assert f'id="p-{group.slug}"' in page, f"{group.slug} has no panel"
        assert f"#t-{group.slug}:checked ~ .panels #p-{group.slug}" in page, (
            f"{group.slug} has a tab that reveals nothing")


def test_slugs_are_unique():
    """`core` yields three groups sharing a name, which is why the rail keys
    off the slug — two panels with one id would leave one unreachable."""
    slugs = [g.slug for g in settings_form.groups()]
    assert len(slugs) == len(set(slugs))


def test_exactly_one_tab_is_open():
    assert settings_form.render("t").count(" checked>") == 1


def test_a_rejected_field_opens_its_own_tab():
    """A banner naming a field three tabs away is a banner nobody can act on."""
    setting = schema.get("OLLAMA_NUM_CTX")
    page = settings_form.render("t", [], [f"{setting.label}: 'x' is not a number."])
    assert f'id="t-model" checked' in page
    assert '<span class="flag">' in page


def test_a_clean_page_opens_on_the_first_group():
    first = settings_form.groups()[0]
    page = settings_form.render("t")
    assert f'id="t-{first.slug}" checked' in page
    assert '<span class="flag">' not in page


def test_every_group_carries_an_accent():
    for group in settings_form.groups():
        assert group.accent.startswith("#"), f"{group.slug} has no accent colour"


# ---- the mark ------------------------------------------------------------------

def test_the_logo_is_inlined_in_the_page():
    """Inlined, not linked: the server has no static route, and it may be
    running with no network at all."""
    page = settings_form.render("t")
    assert '<div class="brand">' in page
    assert "<svg" in page


def test_the_logo_ships_inside_the_package():
    """Installed with `uv tool install` there is no checkout to read from, so
    the file has to sit under scribejay/ and be listed in package-data."""
    import tomllib
    from pathlib import Path

    art = Path(settings_form.__file__).resolve().parent.parent / "assets" / "scribejay.svg"
    assert art.is_file(), "scribejay/assets/scribejay.svg is missing"

    root = Path(__file__).resolve().parent.parent
    data = tomllib.loads((root / "pyproject.toml").read_text())
    included = data["tool"]["setuptools"]["package-data"]["scribejay"]
    assert "assets/*" in included, "assets/ would not travel inside the wheel"


def test_a_missing_logo_does_not_break_the_page(monkeypatch):
    """Missing artwork is cosmetic. It is not a reason to fail to render the
    one screen a user opens to fix a broken setting."""
    monkeypatch.setattr(settings_form, "LOGO", "")
    page = settings_form.render("t")
    assert "ScribeJay settings" in page


# ---- the event-colour tab -------------------------------------------------------
# The colour table is the one panel not built from `schema.SETTINGS`: it is a
# list of rows, not a value. What is tested here is that editing one colour
# leaves everything else in the section exactly as it was.

def _categories():
    return config.section("calendar")["categories"]


def test_the_colour_tab_has_a_field_for_every_category():
    page = settings_form.render("t")
    assert 'id="p-colors"' in page
    for index, _ in settings_form.calendar_rows():
        assert f'name="cal_color_{index}"' in page


def test_saving_a_colour_writes_the_id_and_the_name_together():
    """Two fields for one fact. The form writes the name from the id so they
    cannot drift — Google paints the id, the colorizer shows the model the
    name, and a category labelled Grape but painted Peacock trains it on a lie."""
    index, entry = settings_form.calendar_rows()[0]
    saved, errors = settings_form.apply({f"cal_color_{index}": "2"})
    assert not errors
    assert _categories()[index]["color_id"] == "2"
    assert _categories()[index]["color_name"] == "Sage"


def test_a_colour_change_leaves_the_name_hint_and_role_alone():
    index, before = next((i, c) for i, c in settings_form.calendar_rows()
                         if c.get("role") and c.get("hint"))
    name, hint, role = before["name"], before["hint"], before["role"]
    settings_form.apply({f"cal_color_{index}": "8"})
    after = _categories()[index]
    assert (after["name"], after["hint"], after["role"]) == (name, hint, role)


def test_a_colour_google_does_not_have_is_rejected_and_nothing_is_written():
    index, entry = settings_form.calendar_rows()[0]
    was = _categories()[index]["color_id"]
    saved, errors = settings_form.apply(
        {f"cal_color_{index}": "12", "TIMEZONE": "America/New_York"})
    assert errors and "eleven event colours" in errors[0]
    assert not saved
    assert _categories()[index]["color_id"] == was


def test_a_rejected_colour_opens_the_colour_tab():
    entry = settings_form.calendar_rows()[0][1]
    page = settings_form.render("t", [], [f"{entry['name']}: '12' is not one of "
                                          f"Google's eleven event colours."])
    assert 'id="t-colors" checked' in page


def test_an_unshowable_category_is_neither_shown_nor_overwritten():
    """A malformed entry cannot be edited from a dropdown, so it is skipped —
    but the index the form submits is its position in the *stored* list, so
    skipping it must not renumber the rows below it."""
    config.set_preference("calendar", {"categories": [
        {"name": "Broken"},                       # no color_id: not editable
        {"name": "Fine", "color_id": "1", "color_name": "Lavender"},
    ]})
    config.flush()

    rows = settings_form.calendar_rows()
    assert [i for i, _ in rows] == [1], "the malformed entry should be skipped"

    settings_form.apply({"cal_color_1": "11"})
    after = _categories()
    assert after[0] == {"name": "Broken"}, "the entry that was skipped was edited"
    assert after[1]["color_id"] == "11"


def test_no_calendar_categories_means_no_colour_tab():
    config.set_preference("calendar", {"categories": []})
    config.flush()
    assert "colors" not in {g.slug for g in settings_form.groups()}


# ---- the exclusion lists --------------------------------------------------------
# Two lists of short strings, edited as one entry per line. What is tested here
# is the round trip — what the box shows is what `activity.py` reads — and that
# a domain typed as a URL is refused rather than quietly never matching.

def _learnings():
    return config.section("learnings")


def test_the_exclusions_tab_has_a_box_for_each_list():
    page = settings_form.render("t")
    assert 'id="p-exclusions"' in page
    for name, _, _ in settings_form.EXCLUSION_LISTS:
        assert f'name="learnings_{name}"' in page


def test_a_stored_list_shows_one_entry_per_line():
    config.set_preference("learnings", {"excluded_domains": ["a.com", "b.com"]})
    config.flush()
    assert settings_form.exclusion_lines("excluded_domains") == "a.com\nb.com"


def test_saving_splits_lines_and_drops_the_blank_ones():
    saved, errors = settings_form.apply(
        {"learnings_excluded_keywords": "  payroll \n\n  divorce\n\n"})
    assert not errors
    assert _learnings()["excluded_keywords"] == ["payroll", "divorce"]


def test_an_emptied_box_clears_the_list():
    """Unlike a secret, a blank box here means "exclude nothing" — the value is
    shown on every visit, so blank is a deliberate answer, not a missing one."""
    settings_form.apply({"learnings_excluded_keywords": "payroll"})
    settings_form.apply({"learnings_excluded_keywords": ""})
    assert _learnings()["excluded_keywords"] == []


def test_a_domain_is_lowercased_because_matching_is():
    settings_form.apply({"learnings_excluded_domains": "SharePoint.COM"})
    assert _learnings()["excluded_domains"] == ["sharepoint.com"]


def test_a_url_is_not_a_domain():
    """`activity.py` matches the host only, so a pasted URL would sit in the
    list looking right and never match anything."""
    saved, errors = settings_form.apply(
        {"learnings_excluded_domains": "https://sharepoint.com/sites/hr"})
    assert errors and "bare domain" in errors[0]
    assert not saved


def test_a_rejected_domain_opens_the_exclusions_tab():
    page = settings_form.render(
        "t", [], ["Excluded domains: 'x/y' is not a bare domain. Enter just "
                  "the host, e.g. sharepoint.com."])
    assert 'id="t-exclusions" checked' in page


def test_the_other_list_is_untouched_when_only_one_is_submitted():
    config.set_preference("learnings", {"excluded_keywords": ["payroll"],
                                        "excluded_domains": ["a.com"]})
    config.flush()
    settings_form.apply({"learnings_excluded_domains": "b.com"})
    assert _learnings()["excluded_keywords"] == ["payroll"]


def test_the_chrome_test_button_asks_for_yesterday_only(monkeypatch):
    """days_ago=1 builds a window running to *today* 23:59, so the count
    included today's browsing and was then printed as "row(s) for yesterday".

    That matters because `doctor --probe` calls this same function and promises
    what it prints is what tomorrow's 4:15 run will see. A healthy-looking
    number made entirely of today's rows breaks that promise.
    """
    from scribejay.sources import chrome

    seen = {}
    monkeypatch.setattr(chrome, "fetch_chrome_history",
                        lambda *a, **k: seen.update(k) or {"sites": []})
    day = settings_form._yesterday()[2]

    settings_form.test_feature("chrome")

    assert seen["start"] == str(day)
    assert seen["end"] == str(day)
    assert "days_ago" not in seen


def test_a_refusal_page_cannot_carry_a_header_the_caller_wrote(session):
    """The 403 body quotes the offending Host or Origin header back to the
    caller, so the header is attacker-chosen text going into an HTML page.

    The Host guard fires before the token is even read, which is what makes
    this reachable: any page the user has open can point a hostile name at
    127.0.0.1 and make this server render whatever it wrote in that header.

    Driven through the real `_guard`, not asserted against the source. The
    handler class is built per request and never instantiated normally, so the
    instance is made without __init__ and only the two attributes _guard
    touches are supplied — no socket is opened and no thread is started, which
    tests/conftest.py forbids anyway.
    """
    handler_cls = settings_server.make_handler(session)
    handler = handler_cls.__new__(handler_cls)
    handler.headers = headers(host="<script>alert(1)</script>")
    sent = []
    handler._send = lambda status, body: sent.append((status, body))

    assert handler_cls._guard(handler, "GET", {}, {}) is False
    status, body = sent[0]
    assert status == 403
    # The header is still shown — that is the point of naming it — but as text.
    assert "<script>" not in body
    assert "&lt;script&gt;" in body


def test_a_system_folder_under_var_is_refused_on_macos():
    """/var resolves to /private/var on macOS, so a "/var" root alone never
    matched. Checked on the resolved path, as validate_path stores it."""
    setting = next(s for s in schema.SETTINGS if s.key == "LEARNINGS_DIR")
    _, error = settings_form.validate_path(setting, "/var/log")
    assert "will not write to" in error


def test_the_users_own_temp_folder_under_var_is_still_allowed(tmp_path):
    setting = next(s for s in schema.SETTINGS if s.key == "LEARNINGS_DIR")
    stored, error = settings_form.validate_path(setting, str(tmp_path))
    assert (stored, error) == (str(tmp_path.resolve()), "")
