"""Is this API key accepted? One free `GET /v1/models` (spec 2026-12-03, Part 1).

It proves the key is accepted. It does NOT prove the account has credit: only a
real rating shows that (claude-api skill, shared/api-sign-in.md). A 402 here is
still a valid key, so it is saved as `out_of_credit`, not refused.

Logs carry the error TYPE and HTTP status only. Never the key, and never the
exception text.

Where the key may go: only to ANTHROPIC_ORIGIN. The base URL is pinned (so
ANTHROPIC_BASE_URL is ignored), and redirects are off, because httpx keeps
X-Api-Key when it follows a redirect to another host.
"""

from __future__ import annotations

import logging
from typing import Literal

import anthropic
import httpx

_logger = logging.getLogger(__name__)

# The SDK logs every reply's headers at DEBUG (anthropic/_base_client.py,
# "HTTP Response: ..."). Anything a reply echoes would land in our logs, so the
# SDK's logger never runs below INFO in this app.
logging.getLogger("anthropic").setLevel(logging.INFO)

ANTHROPIC_ORIGIN = "https://api.anthropic.com"

CheckOutcome = Literal["working", "out_of_credit", "rejected", "unavailable"]


def check_key(
    api_key: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 10.0
) -> CheckOutcome:
    http = httpx.Client(transport=transport, follow_redirects=False, timeout=timeout)
    client = anthropic.Anthropic(
        api_key=api_key,
        base_url=ANTHROPIC_ORIGIN,
        max_retries=0,
        timeout=timeout,
        http_client=http,
    )
    try:
        client.models.list(limit=1)
    except anthropic.APIStatusError as e:
        if e.status_code in (401, 403):
            return "rejected"
        if e.status_code == 402:
            return "out_of_credit"
        _logger.warning(
            "api_key.check_unavailable",
            extra={"event": "api_key_check_unavailable", "status": e.status_code},
        )
        return "unavailable"
    except anthropic.APIError as e:
        _logger.warning(
            "api_key.check_unavailable",
            extra={"event": "api_key_check_unavailable", "error_type": type(e).__name__},
        )
        return "unavailable"
    except Exception as e:
        # An unexpected reply (e.g. a proxy's HTML page) must not become a 500.
        _logger.warning(
            "api_key.check_unavailable",
            extra={"event": "api_key_check_unavailable", "error_type": type(e).__name__},
        )
        return "unavailable"
    finally:
        client.close()
    return "working"
