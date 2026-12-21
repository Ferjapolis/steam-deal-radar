from __future__ import annotations

import time
from typing import Any

import httpx

USER_AGENT = "steam-deal-radar/0.1 (+https://github.com/)"

# Se reemplaza en tests para no dormir de verdad.
_sleep = time.sleep


def make_client(timeout: float = 30.0) -> httpx.Client:
    return httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT})


def request_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_retries: int = 4,
    **kwargs: Any,
) -> Any:
    """Request con reintentos en 429/5xx, respetando Retry-After."""
    for attempt in range(max_retries + 1):
        response = client.request(method, url, **kwargs)
        retryable = response.status_code == 429 or response.status_code >= 500
        if retryable and attempt < max_retries:
            retry_after = response.headers.get("Retry-After")
            try:
                wait = float(retry_after) if retry_after else 2.0**attempt
            except ValueError:
                wait = 2.0**attempt
            _sleep(min(wait, 60.0))
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError("unreachable")
