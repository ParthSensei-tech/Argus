"""The sliding-window limiter in `app/main.py` — the one thing standing between a judge's burst
and the free-tier request ceiling.

The rest of the suite raises the ceiling (see conftest) because every TestClient request shares a
bucket and the product default would fail whichever file ran 30th. These tests put it back.
"""

from types import SimpleNamespace

import pytest

import app.main as main


@pytest.fixture()
def burst_client(client, monkeypatch):
    """A client whose requests land in a bucket nobody else touches, at a two-request ceiling."""
    token = "Bearer limiter-test"
    monkeypatch.setattr(main.settings, "RATE_LIMIT_PER_MINUTE", 2)
    main._hits.pop(token, None)
    headers = {"authorization": token}
    try:
        yield client, headers
    finally:
        main._hits.pop(token, None)


def test_the_third_request_in_a_minute_is_refused_and_says_when_to_come_back(burst_client):
    client, headers = burst_client

    assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 200
    assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 200

    refused = client.get("/api/v1/meta/capabilities", headers=headers)
    assert refused.status_code == 429
    # A bare 429 makes a polling client guess, and the guess it makes is "retry immediately".
    assert refused.headers["retry-after"] == "60"


def test_the_ceiling_applies_to_the_caller_that_hit_it_and_nobody_else(burst_client):
    client, headers = burst_client
    client.get("/api/v1/meta/capabilities", headers=headers)
    client.get("/api/v1/meta/capabilities", headers=headers)

    assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 429
    assert client.get("/api/v1/meta/capabilities",
                      headers={"authorization": "Bearer another-caller"}).status_code == 200


def test_the_window_slides_so_a_short_burst_does_not_ban_a_user_for_the_rest_of_the_minute(burst_client, monkeypatch):
    client, headers = burst_client
    clock = [1_000.0]
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    for _ in range(2):
        assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 200
    assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 429

    clock[0] += 61
    assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 200


def test_the_health_check_stays_answerable_when_a_caller_is_limited(burst_client):
    """Render's keep-warm ping and any uptime monitor must not be judged by the same ceiling."""
    client, headers = burst_client
    for _ in range(4):
        client.get("/api/v1/meta/capabilities", headers=headers)

    assert client.get("/api/v1/meta/capabilities", headers=headers).status_code == 429
    assert client.get("/health").status_code == 200
