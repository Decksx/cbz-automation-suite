"""Absolute browser expiry uses monotonic time and never touches job state."""
from dataclasses import replace

import pytest

from comic_automation.web.security import RequestRefused, SecretStore, SESSION_TTL_SECONDS
from web_support import call, login, make_app


def test_session_deadline_is_absolute_and_independent_of_wall_clock():
    wall, mono = [1000.0], [10.0]
    store = SecretStore(operator="tester", clock=lambda: wall[0], monotonic=lambda: mono[0])
    session = store.create_session()
    cookies = {session.cookie_name: session.session_id}
    mono[0] += SESSION_TTL_SECONDS - 1
    wall[0] = -1000000  # A wall clock correction cannot extend browser access.
    assert store.session_for(cookies, session.browser_key) is session
    assert store.session_valid(session)
    assert not store.session_valid(replace(session))  # Same values, foreign object.
    mono[0] += 1
    assert not store.session_valid(session)
    with pytest.raises(RequestRefused) as refused:
        store.session_for(cookies, session.browser_key)
    assert (refused.value.status, refused.value.code) == (401, "SESSION_EXPIRED")


def test_expired_http_session_can_sign_in_again_without_restarting_jobs(tmp_path):
    app = make_app(tmp_path)
    mono = [100.0]
    app.secrets.monotonic = lambda: mono[0]
    auth, _ = login(app)
    mono[0] += SESSION_TTL_SECONDS
    result = call(app, "GET", "/api/session", headers=auth)
    assert result.status == 401 and result.json["error"] == "SESSION_EXPIRED"
    fresh, _ = login(app)
    assert call(app, "GET", "/api/session", headers=fresh).status == 200
    assert call(app, "GET", "/api/session", headers=auth).status == 401


def test_new_server_store_cannot_validate_an_old_session():
    old, new = SecretStore("old"), SecretStore("new")
    session = old.create_session()
    assert old.session_valid(session)
    assert not new.session_valid(session)
