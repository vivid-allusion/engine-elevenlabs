"""The one provider call: text to speech answers in the same response with the
sound file's bytes, so there is nothing to poll.

Kept apart from ``engine.py`` so the batch loop stays about control flow.
"""

from __future__ import annotations

from collections.abc import Callable

from .transport import ProviderError

RequestFn = Callable[..., bytes]


def speak(request: RequestFn, voice_id: str, body: dict, query: dict) -> bytes:
    """POST one text to ElevenLabs and return the speech it sends back."""
    data = request(
        "POST",
        f"v1/text-to-speech/{voice_id}",
        body,
        params=query,
    )
    if not data:
        raise ProviderError(200, "The provider answered with no audio")
    return data
