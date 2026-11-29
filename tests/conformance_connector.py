"""The four answers the conformance suite needs from this engine."""

from __future__ import annotations

from engine_conformance import Behaviours, Call, Connector, Provider


class Connector(Connector):
    package = "engine_elevenlabs"

    entries = {"text_to_image": "AUD-Models/eleven_v3.toml"}

    provider_modules = ()
    supports_polling = False

    def install(self, monkeypatch, behaviours: Behaviours) -> Provider:
        provider = Provider()
        state = {"submit": list(behaviours.submit_errors)}

        class FakeClient:
            def request_bytes(self, method, path, payload=None, *, headers=None, params=None):
                # The suite reads one flat payload; ElevenLabs splits it over the
                # path, the query and voice_settings.
                body = dict(payload)
                flat = {**body.pop("voice_settings", {}), **body, **(params or {})}
                flat["voice_id"] = path.rsplit("/", 1)[-1]
                flat["prompt"] = flat.pop("text")
                provider.calls.append(Call(kind="submit", payload=flat, path=path))
                if behaviours.download_error is not None:
                    raise behaviours.download_error
                if behaviours.submit_error is not None:
                    raise behaviours.submit_error
                if state["submit"]:
                    raise state["submit"].pop(0)
                return behaviours.result_bytes if behaviours.result_urls else b""

        fake = FakeClient()
        monkeypatch.setattr(self.engine_class(), "_client", lambda _self: fake)
        return provider
