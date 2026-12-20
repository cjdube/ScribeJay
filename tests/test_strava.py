"""Tests for scribejay/sources/strava.py — the refresh-token exchange, the activity
formatting/mapping, and fetch_strava's target-date filtering and error
handling. The Strava HTTP calls are stubbed.

_get_activities queries a window around the day it is given, so its tests
pass a fixed day; date filtering is covered through fetch_strava with a
stubbed internal.

The zone is pinned, not inherited — and pinned to one the host does not have.
Strava stamps start_date in UTC and our day windows are local, so the two tests
at the bottom use a TIMEZONE far from both UTC and the developer's own zone;
pinning the host's zone would let a broken conversion agree with a fixed one
(docs/timezones.md)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from scribejay.sources import strava


class _Resp:
    def __init__(self, payload, ok=True, status=200):
        self._payload = payload
        self.ok = ok
        self.status_code = status
        self.text = "error body"

    def json(self):
        return self._payload


def test_get_access_token_returns_token(monkeypatch):
    monkeypatch.setattr(strava.requests, "post",
                        lambda *a, **k: _Resp({"access_token": "tok"}))
    assert strava._get_access_token("id", "secret", "refresh") == "tok"


def test_get_access_token_raises_on_failure(monkeypatch):
    monkeypatch.setattr(strava.requests, "post",
                        lambda *a, **k: _Resp({}, ok=False, status=401))
    try:
        strava._get_access_token("id", "secret", "refresh")
        assert False, "should have raised"
    except RuntimeError as e:
        assert "401" in str(e)


def test_get_activities_maps_and_rounds(monkeypatch):
    monkeypatch.setattr(strava, "_get_access_token", lambda *a, **k: "tok")
    recent = "2026-07-13T12:00:00Z"
    monkeypatch.setattr(strava.requests, "get", lambda *a, **k: _Resp([{
        "id": 7, "name": "Ride", "type": "Ride", "start_date": recent,
        "elapsed_time": 3660, "distance": 12345.6, "total_elevation_gain": 88,
    }]))
    out = strava._get_activities("id", "secret", "refresh", date(2026, 7, 13))
    assert len(out) == 1
    assert out[0]["distance_km"] == 12.35   # 12345.6 m -> km, 2dp
    assert out[0]["duration_minutes"] == 61  # 3660 s // 60
    assert out[0]["elevation_gain_m"] == 88
    assert out[0]["name"] == "Ride" and out[0]["type"] == "Ride"


def test_get_activities_raises_without_credentials(monkeypatch):
    # No client id/secret/refresh via arg or env -> a clear RuntimeError, which
    # fetch_strava turns into an error dict (see below).
    for var in ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET", "STRAVA_REFRESH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    try:
        strava._get_activities(None, None, None, date(2026, 7, 13))
        assert False, "should have raised"
    except RuntimeError as e:
        assert "Strava credentials" in str(e)


def test_fetch_strava_filters_to_target_date(monkeypatch):
    monkeypatch.setattr(strava, "_get_activities", lambda *a, **k: [
        {"id": 1, "name": "Run A", "type": "Run", "date": "2026-07-08",
         "start_time": "06:30", "end_time": "07:30",
         "distance_km": 5.0, "duration_minutes": 60, "elevation_gain_m": 10},
        {"id": 2, "name": "Run B", "type": "Run", "date": "2026-07-09",
         "start_time": "06:30", "end_time": "07:30",
         "distance_km": 3.0, "duration_minutes": 30, "elevation_gain_m": 5},
    ])
    out = strava.fetch_strava("2026-07-08")
    assert out["date"] == "2026-07-08"
    assert out["activity_count"] == 1
    assert out["activities"][0]["strava_id"] == 1
    assert out["activities"][0]["name"] == "Run A"


def test_fetch_strava_returns_error_dict_on_failure(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("Missing Strava credentials")
    monkeypatch.setattr(strava, "_get_activities", boom)
    out = strava.fetch_strava("today")
    assert out["activity_count"] == 0 and out["activities"] == []
    assert "Missing Strava credentials" in out["error"]


def test_get_activities_dates_a_ride_in_the_configured_zone(monkeypatch):
    """20:00Z on Jul 13 is 6am on Jul **14** in Sydney.

    .astimezone() with no argument used the *machine's* zone, which silently
    ignored TIMEZONE. Sydney is the fixture zone on purpose: pinning the host's
    own zone proves nothing, because the broken call and the fixed one then
    agree. This stamp lands on a different date in Sydney than in either UTC
    (Jul 13, 20:00) or America/New_York (Jul 13, 16:00), so the assertion fails
    without the fix wherever the suite runs.
    """
    monkeypatch.setenv("TIMEZONE", "Australia/Sydney")
    monkeypatch.setattr(strava, "_get_access_token", lambda *a, **k: "tok")
    monkeypatch.setattr(strava.requests, "get", lambda *a, **k: _Resp([{
        "id": 7, "name": "Morning Ride", "type": "Ride",
        "start_date": "2026-07-13T20:00:00Z",
        "elapsed_time": 1800, "distance": 5000, "total_elevation_gain": 0,
    }]))

    out = strava._get_activities("id", "secret", "refresh", date(2026, 7, 14))

    assert len(out) == 1
    assert out[0]["date"] == "2026-07-14"
    assert out[0]["start_time"] == "06:00"
    assert out[0]["end_time"] == "06:30"


def test_fetch_strava_resolves_yesterday_in_the_configured_zone(monkeypatch):
    """"yesterday" must mean yesterday in TIMEZONE, not on the host clock.

    Asserted on the argument rather than the result: no pair of zones differs
    for a whole day, so comparing two resolved dates would pass by luck for
    part of every day. What must hold at every hour is that fetch_strava hands
    resolve_date a `today` built from the configured zone — the same zone
    _get_activities buckets each activity into.
    """
    monkeypatch.setenv("TIMEZONE", "Pacific/Kiritimati")   # UTC+14
    monkeypatch.setattr(strava, "_get_activities", lambda *a, **k: [])

    seen = {}
    real = strava.resolve_date

    def spy(date_str, **kwargs):
        seen.update(kwargs)
        return real(date_str, **kwargs)

    monkeypatch.setattr(strava, "resolve_date", spy)
    strava.fetch_strava(date="yesterday")

    assert seen["today"] == datetime.now(ZoneInfo("Pacific/Kiritimati")).date()


def test_authorize_stores_the_token_in_the_keychain_and_never_prints_it(
        monkeypatch, capsys):
    stored = {}
    monkeypatch.setattr(strava, "resolve_key", lambda name, arg=None: "x")
    monkeypatch.setattr("builtins.input", lambda prompt: "code")
    monkeypatch.setattr(strava.requests, "post",
                        lambda *a, **k: _Resp({"refresh_token": "rt-secret"}))
    monkeypatch.setattr(strava.secrets, "set",
                        lambda name, value: stored.update({name: value}) or True)

    assert strava._authorize() == 0
    assert stored == {"STRAVA_REFRESH_TOKEN": "rt-secret"}
    assert "rt-secret" not in capsys.readouterr().out


def test_authorize_fails_when_the_keychain_refuses(monkeypatch):
    monkeypatch.setattr(strava, "resolve_key", lambda name, arg=None: "x")
    monkeypatch.setattr("builtins.input", lambda prompt: "code")
    monkeypatch.setattr(strava.requests, "post",
                        lambda *a, **k: _Resp({"refresh_token": "rt-secret"}))
    monkeypatch.setattr(strava.secrets, "set", lambda name, value: False)
    assert strava._authorize() == 1


def test_an_old_date_queries_its_own_window(monkeypatch):
    """A hand-run --date months back used to query the last 30 days only, and
    silently found nothing."""
    monkeypatch.setenv("TIMEZONE", "UTC")
    monkeypatch.setattr(strava, "_get_access_token", lambda *a, **k: "tok")
    seen = {}
    monkeypatch.setattr(strava.requests, "get",
                        lambda url, params, **k: seen.update(params) or _Resp([{
                            "id": 9, "name": "Old Ride", "type": "Ride",
                            "start_date": "2025-01-01T09:00:00Z", "elapsed_time": 600}]))
    out = strava.fetch_strava("2025-01-01", "id", "secret", "refresh")
    assert out["activity_count"] == 1
    assert seen["after"] == int(datetime(2024, 12, 31, tzinfo=ZoneInfo("UTC")).timestamp())
    assert seen["before"] == int(datetime(2025, 1, 3, tzinfo=ZoneInfo("UTC")).timestamp())


def test_a_rotated_refresh_token_replaces_the_keychain_one(monkeypatch):
    stored = {"STRAVA_REFRESH_TOKEN": "old"}
    monkeypatch.setattr(strava.secrets, "get", stored.get)
    monkeypatch.setattr(strava.secrets, "set", lambda k, v: stored.update({k: v}) or True)
    monkeypatch.setattr(strava.requests, "post", lambda *a, **k: _Resp(
        {"access_token": "tok", "refresh_token": "new"}))
    assert strava._get_access_token("id", "secret", "old") == "tok"
    assert stored["STRAVA_REFRESH_TOKEN"] == "new"


def test_a_token_passed_by_hand_is_never_written_to_the_keychain(monkeypatch):
    stored = {"STRAVA_REFRESH_TOKEN": "keychain-one"}
    monkeypatch.setattr(strava.secrets, "get", stored.get)
    monkeypatch.setattr(strava.secrets, "set", lambda k, v: stored.update({k: v}) or True)
    monkeypatch.setattr(strava.requests, "post", lambda *a, **k: _Resp(
        {"access_token": "tok", "refresh_token": "new"}))
    strava._get_access_token("id", "secret", "typed-by-hand")
    assert stored["STRAVA_REFRESH_TOKEN"] == "keychain-one"
