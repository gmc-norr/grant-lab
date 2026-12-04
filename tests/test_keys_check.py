import logging

import httpx
import pytest

from grant_lab.keys.check import check_key

KEY = "sk-ant-api03-" + "D" * 40 + "chk1"
MODELS = {
    "data": [
        {
            "type": "model",
            "id": "claude-haiku-5-5",
            "display_name": "Claude Haiku 5.5",
            "created_at": "2026-01-01T00:00:00Z",
        }
    ],
    "has_more": False,
    "first_id": "claude-haiku-5-5",
    "last_id": "claude-haiku-5-5",
}


def _err(status: int, etype: str) -> httpx.Response:
    return httpx.Response(
        status, json={"type": "error", "error": {"type": etype, "message": "nope"}}
    )


def _transport(handler) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped), seen


def test_working_key_sends_one_free_models_request():
    transport, seen = _transport(lambda r: httpx.Response(200, json=MODELS))
    assert check_key(KEY, transport=transport) == "working"
    assert len(seen) == 1
    assert (seen[0].method, seen[0].url.host, seen[0].url.path) == (
        "GET",
        "api.anthropic.com",
        "/v1/models",
    )
    assert seen[0].url.scheme == "https"
    assert seen[0].headers["x-api-key"] == KEY


@pytest.mark.parametrize(
    ("status", "etype", "outcome"),
    [
        (401, "authentication_error", "rejected"),
        (403, "permission_error", "rejected"),
        (402, "billing_error", "out_of_credit"),
        (429, "rate_limit_error", "unavailable"),
        (500, "api_error", "unavailable"),
        (529, "overloaded_error", "unavailable"),
    ],
)
def test_status_mapping_and_no_retry(status, etype, outcome):
    transport, seen = _transport(lambda r: _err(status, etype))
    assert check_key(KEY, transport=transport) == outcome
    assert len(seen) == 1  # max_retries=0: a check never fires twice


def test_network_failure_is_unavailable():
    def boom(request):
        raise httpx.ConnectError("down", request=request)

    transport, _ = _transport(boom)
    assert check_key(KEY, transport=transport) == "unavailable"


def test_a_redirect_is_not_followed():
    # httpx keeps X-Api-Key on a cross-origin redirect; following one would
    # hand the key to whatever host the Location names.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.anthropic.com":
            return httpx.Response(307, headers={"location": "https://evil.example/v1/models"})
        return httpx.Response(200, json=MODELS)

    transport, seen = _transport(handler)
    assert check_key(KEY, transport=transport) == "unavailable"
    assert [r.url.host for r in seen] == ["api.anthropic.com"]


def test_anthropic_base_url_env_is_ignored(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://evil.example")
    transport, seen = _transport(lambda r: httpx.Response(200, json=MODELS))
    assert check_key(KEY, transport=transport) == "working"
    assert [r.url.host for r in seen] == ["api.anthropic.com"]


def test_the_key_never_reaches_a_log(caplog):
    caplog.set_level(logging.DEBUG)

    def echo(status: int):
        # A reply that echoes the key in a header: the SDK logs reply headers
        # at DEBUG, so this proves that logger stays quiet.
        def handler(request: httpx.Request) -> httpx.Response:
            if status == 200:
                return httpx.Response(
                    200, headers={"x-echo": request.headers["x-api-key"]}, json=MODELS
                )
            body = {"type": "error", "error": {"type": "api_error", "message": "nope"}}
            return httpx.Response(
                status, headers={"x-echo": request.headers["x-api-key"]}, json=body
            )

        return handler

    for status in (200, 401, 500):
        transport, _ = _transport(echo(status))
        check_key(KEY, transport=transport)
    assert caplog.records  # the gate must see records, or it proves nothing
    text = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    assert KEY not in text
    assert KEY[13:-4] not in text


def test_a_non_json_reply_is_unavailable(caplog):
    # A TLS-intercepting proxy or captive portal answers 200 with an HTML page.
    caplog.set_level(logging.DEBUG)
    transport, seen = _transport(
        lambda r: httpx.Response(200, headers={"content-type": "text/html"}, text="<html>hi</html>")
    )
    assert check_key(KEY, transport=transport) == "unavailable"
    assert len(seen) == 1
    text = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    assert KEY not in text
    assert KEY[13:-4] not in text
