"""The Engine: one interface, one entry point, no provider knowledge in the
Generator.

``Engine(profile, output_dir, api_key, on_progress)`` and ``run(inputs) ->
list[OutputFile]``. Everything provider-specific lives in the sibling modules;
everything the Generator sees is here.

The shape of a run, per input file:

1. preflight once per batch — endpoint, key, concurrency;
2. per file: build the request from the profile, the catalogue entry and the
   file; send it; save the speech that comes back;
3. per file: exactly one result per saved file, or one error result that names
   the file it would have written.

What it refuses to do, on purpose: invent a media key, send an undeclared
parameter, treat a provider's empty answer as a success, or keep spending after
an error that will fail every remaining file.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import outputs, tasks, transport
from .catalog import Catalog, EndpointSpec, load_catalog
from .datatypes import EngineError, InputFile, OutputFile, ProgressEvent
from .payloads import build_input, compose_prompt, request_parts


class Engine:
    PLATFORM: str = "elevenlabs"
    PROVIDER_NAME: str = "ElevenLabs"
    PROVIDER_HOMEPAGE: str = "https://elevenlabs.io"
    API_KEY_ENV_VAR: str = "ELEVENLABS_API_KEY"
    API_KEY_PATTERN: str = r".+"
    BASE_URL: str = "https://api.elevenlabs.io"

    def __init__(
        self,
        profile: dict,
        output_dir: str | Path,
        api_key: str | None = None,
        on_progress: Callable[[str], None] | None = None,
    ):
        self._profile = profile
        self._output_dir = Path(output_dir)
        self._api_key = api_key
        self._on_progress = on_progress
        self._prefix = profile.get("prompt_prefix", "")
        self._suffix = profile.get("prompt_suffix", "")
        self._base_url = str(profile.get("base_url") or profile.get("api_base_url") or self.BASE_URL)
        self._concurrency = profile.get("concurrency", 1)
        self._catalog: Catalog = load_catalog()
        self._client_instance: transport.Client | None = None
        self._client_lock = threading.Lock()
        self._consecutive_retryable = 0
        self._counter_lock = threading.Lock()

    # ── entry point ───────────────────────────────────────────────────────

    def run(self, inputs: list[InputFile]) -> list[OutputFile]:
        self._validate_preflight()
        self._output_dir.mkdir(parents=True, exist_ok=True)
        if self._concurrency > 1 and len(inputs) > 1:
            from . import runner

            return runner.run_batch(self, inputs)
        return self._run_serial(inputs)

    def _run_serial(self, inputs: list[InputFile]) -> list[OutputFile]:
        results: list[OutputFile] = []
        total = len(inputs)
        stop = threading.Event()
        for index, item in enumerate(inputs):
            results.extend(self._run_one(index, total, item, stop))
            if stop.is_set():
                break
        return results

    # ── one input file ────────────────────────────────────────────────────

    def _run_one(
        self, index: int, total: int, item: InputFile, stop: threading.Event | None = None
    ) -> list[OutputFile]:
        spec = self._catalog.get(self._profile["endpoint"])
        params = dict(self._profile.get("parameters", {}))
        media_type = self._media_type(spec)

        stem = item.path.stem
        current = index + 1
        prefix = f"[{current}/{total}]"
        rel_dir = str(item.metadata.get("relative_dir", "") or "")
        dest_dir = self._output_dir / rel_dir if rel_dir else self._output_dir
        ext = outputs.default_extension(self._profile, media_type)
        expected = dest_dir / f"{outputs.output_name(stem, index, ext)}"

        delay = float(self._profile.get("delay_between_requests", 0.0))
        if index > 0 and delay > 0:
            time.sleep(delay)

        prompt = compose_prompt(self._profile, item)
        if spec.prompt_required and not prompt:
            self._emit(f"{prefix} Empty prompt after applying prefix/suffix", level="error")
            return [self._error(item, expected, media_type, "Empty prompt after applying prefix/suffix")]

        self._emit(f"{prefix} 📡 Calling {self.PROVIDER_NAME} ({spec.model})...")
        self._emit(f"{prefix} 📝 Markdown: {item.path.name}")

        api_payload: dict | None = None
        try:
            api_payload, warnings = build_input(self._profile, spec, params, prompt, item)
            for warning in warnings:
                self._emit(f"{prefix} ⚠️  {warning}", level="warning")

            speech = self._dispatch(api_payload, spec, prefix)
            self._emit(f"{prefix} 📦 Payload: {api_payload}")
            saved = outputs.save_file(dest_dir, speech, ext, stem, index)
            self._emit(f"{prefix} 💾 Saved: {saved.name}", current=current, total=total,
                       saved_path=saved)
            self._reset_breaker()
            return [
                OutputFile(
                    source_path=item.path,
                    path=saved,
                    status="ok",
                    media_type=media_type,
                    metadata={"api_payload": api_payload},
                )
            ]

        except EngineError as exc:
            self._emit(f"{prefix} Error: {exc}", level="error", current=current,
                       total=total, api_payload=api_payload)
            return [self._error(item, expected, media_type, str(exc), api_payload=api_payload)]

        except Exception as exc:  # noqa: BLE001 - classified, then reported per file
            self._emit(f"{prefix} Error: {exc}", level="error", current=current,
                       total=total, api_payload=api_payload)
            output = self._error(item, expected, media_type, str(exc), api_payload=api_payload)
            if transport.is_batch_fatal(exc):
                self._emit(
                    f"{prefix} 🛑 Fatal provider error — aborting batch. "
                    f"Check the key, balance or spend cap. ({exc})",
                    level="error",
                )
                if stop is not None:
                    stop.set()
                return [output]
            if transport.is_retryable(exc):
                count = self._note_retryable()
                circuit_max = int(self._profile.get("circuit_breaker_max", 3))
                if count >= circuit_max:
                    self._emit(
                        f"{prefix} 🛑 Circuit breaker tripped after {count} "
                        f"consecutive temporary failures — aborting batch.",
                        level="error",
                    )
                    if stop is not None:
                        stop.set()
                    return [output]
            else:
                self._reset_breaker()
            return [output]

    # ── provider calls ────────────────────────────────────────────────────

    def _dispatch(self, payload: dict, spec: EndpointSpec, prefix: str) -> bytes:
        """Send the text, return the speech; or run the lipsync job, return the video."""
        if spec.api_path == "v1/lipsync":
            form = {**payload, "model_id": spec.model.split("/", 1)[1]}
            return tasks.lipsync(
                self._make_request(prefix),
                spec.api_path,
                form,
                float(self._profile.get("poll_interval", 5)),
                float(self._profile.get("poll_timeout", 600)),
            )
        path, body, query = request_parts(payload, spec.model.split("/", 1)[1], spec.api_path)
        return tasks.speak(self._make_request(prefix), path, body, query)

    def _make_request(self, prefix: str) -> Callable[..., bytes]:
        """A retrying request function bound to this batch's retry policy."""

        def note(attempt: int, total: int, sleep: float, long_backoff: bool) -> None:
            label = "model unavailable" if long_backoff else "rate limit"
            self._emit(f"{prefix} ⏳ {label}, retry {attempt}/{total} in {sleep:.1f}s")

        def request(
            method: str,
            path: str,
            payload: dict | None = None,
            *,
            headers: dict[str, str] | None = None,
            params: dict[str, str] | None = None,
            form: dict[str, str] | None = None,
        ) -> bytes:
            return transport.request_with_retry(
                self._client(),
                method,
                path,
                payload,
                headers=headers,
                params=params,
                form=form,
                retries=int(self._profile.get("retry_on_429", 4)),
                base_delay=float(self._profile.get("retry_base_delay", 2.0)),
                on_retry=note,
            )

        return request

    # ── outputs ───────────────────────────────────────────────────────────

    def _error(
        self,
        item: InputFile,
        expected: Path,
        media_type: str,
        message: str,
        api_payload: dict | None = None,
    ) -> OutputFile:
        metadata = {"api_payload": api_payload} if api_payload else {}
        return OutputFile(
            source_path=item.path,
            status="error",
            error_msg=message,
            media_type=media_type,
            expected_path=expected,
            metadata=metadata,
        )

    # ── preflight ─────────────────────────────────────────────────────────

    def _validate_preflight(self) -> None:
        if not self._profile.get("endpoint"):
            raise EngineError("Missing or empty 'endpoint' in profile")
        if (
            isinstance(self._concurrency, bool)
            or not isinstance(self._concurrency, int)
            or self._concurrency < 1
        ):
            raise EngineError(
                f"Invalid 'concurrency' in profile: {self._concurrency!r} — "
                "must be a whole number >= 1"
            )
        if not self._resolve_api_key():
            raise EngineError(f"{self.API_KEY_ENV_VAR} not set in environment or .env file")

    def _resolve_api_key(self) -> str:
        if self._api_key:
            return self._api_key
        return os.environ.get(self.API_KEY_ENV_VAR, "")

    def _client(self) -> transport.Client:
        with self._client_lock:
            if self._client_instance is None:
                timeout = _positive_float(self._profile.get("http_timeout"), transport.DEFAULT_TIMEOUT)
                self._client_instance = transport.Client(
                    api_key=self._resolve_api_key(), base_url=self._base_url, timeout=timeout
                )
            return self._client_instance

    # ── small state ───────────────────────────────────────────────────────

    def _media_type(self, spec: EndpointSpec | None = None) -> str:
        value = self._profile.get("media_type")
        if value:
            return str(value)
        if spec is not None:
            return {"image": "image", "video": "video", "text": "text", "audio": "audio"}.get(
                spec.kind, "image"
            )
        return "image"

    def _note_retryable(self) -> int:
        with self._counter_lock:
            self._consecutive_retryable += 1
            return self._consecutive_retryable

    def _reset_breaker(self) -> None:
        with self._counter_lock:
            self._consecutive_retryable = 0

    # ── progress ──────────────────────────────────────────────────────────

    def _emit(
        self,
        message: str,
        level: str = "info",
        current: int = 0,
        total: int = 0,
        saved_path: Path | None = None,
        api_payload: dict | None = None,
    ) -> None:
        if self._on_progress:
            self._on_progress(
                ProgressEvent(
                    message=message,
                    level=level,
                    current=current,
                    total=total,
                    saved_path=saved_path,
                    api_payload=api_payload,
                )
            )


def _positive_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
