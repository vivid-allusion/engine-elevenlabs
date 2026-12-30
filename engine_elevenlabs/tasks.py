"""The provider calls: text to speech, sound effects and music answer in the same response with the
sound file's bytes, so there is nothing to poll; lipsync is a job that is polled until it is done.

Kept apart from ``engine.py`` so the batch loop stays about control flow.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable

from .datatypes import EngineError
from .transport import ProviderError, download

RequestFn = Callable[..., bytes]


def speak(request: RequestFn, path: str, body: dict, query: dict) -> bytes:
    """POST one text to ElevenLabs and return the sound it sends back."""
    data = request(
        "POST",
        path,
        body,
        params=query,
    )
    if not data:
        raise ProviderError(200, "The provider answered with no audio")
    return data


def lipsync(request: RequestFn, path: str, form: dict, interval: float, timeout: float) -> bytes:
    """Post one lipsync job, wait for it, and return the synced video."""
    accept = {"Accept": "application/json"}
    job = json.loads(request("POST", path, headers=accept, form=form))
    job_url = f"{path}/{job['lipsync_id']}"
    deadline = time.monotonic() + timeout
    while True:
        state = json.loads(request("GET", job_url, headers=accept))
        status = state.get("status")
        if status == "completed":
            break
        if status in ("failed", "rejected"):
            reason = (state.get("error") or {}).get("error") or "no reason given"
            raise EngineError(f"ElevenLabs lipsync job {status}: {reason}")
        if time.monotonic() >= deadline:
            raise EngineError(f"ElevenLabs lipsync job still {status} after {timeout:g}s")
        time.sleep(interval)
    link = (state.get("outputs") or {}).get("synced_video")
    if not link:
        raise EngineError("ElevenLabs lipsync job completed with no synced_video")
    return download(link)
