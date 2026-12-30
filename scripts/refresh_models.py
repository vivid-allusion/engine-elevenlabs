"""Bring AUD-Models up to ElevenLabs' own docs.

    python scripts/refresh_models.py [--docs DIR]

DIR holds models.md and openapi.json. Without it, both are read from
elevenlabs.io (after robots.txt) -- never api.elevenlabs.io, no key.

Models, choices and ranges follow the docs. The hand-made id, label,
description, pricing, setting labels and notes, default voice and language
lists stay as committed.
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import tomllib
import urllib.request
import urllib.robotparser
from pathlib import Path

import certifi

HOST = "https://elevenlabs.io"
MODELS_URL = f"{HOST}/docs/overview/models.md"
OPENAPI_URL = f"{HOST}/docs/openapi/api-reference-2.json"
OUT = Path(__file__).resolve().parent.parent / "engine_elevenlabs" / "endpoints" / "AUD-Models"

API = {"tts": "/v1/text-to-speech/{voice_id}", "sound": "/v1/sound-generation", "music": "/v1/music"}
API_PATH = {"tts": "", "sound": "v1/sound-generation", "music": "v1/music"}
# Left out on purpose: the words, the model, lists and objects, account-only and finetune fields.
SKIP = {"text", "prompt", "model_id", "composition_plan", "enable_logging", "optimize_streaming_latency",
        "xi-api-key", "finetune_id", "finetune_strength", "respect_sections_durations"}
# eleven-v4.md: v4 has no Style, Speed or speaker boost; Clone Strength is v4's alone.
V4 = ("eleven_v4", "eleven_v4_turbo")
V4_NOT = {"style", "speed", "use_speaker_boost"}
UNPRICED = "unset — take the price from the provider's own pricing page before shipping"


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "helmer-refresh-models"})
    with urllib.request.urlopen(request, context=ssl.create_default_context(cafile=certifi.where()), timeout=60) as r:
        return r.read().decode("utf-8")


def read_docs(folder: str | None) -> tuple[str, dict]:
    if folder:
        root = Path(folder)
        return (root / "models.md").read_text(encoding="utf-8"), json.loads((root / "openapi.json").read_text(encoding="utf-8"))
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(fetch(f"{HOST}/robots.txt").splitlines())
    for url in (MODELS_URL, OPENAPI_URL):
        if not robots.can_fetch("*", url):
            sys.exit(f"robots.txt does not allow {url}")
    return fetch(MODELS_URL), json.loads(fetch(OPENAPI_URL))


def resolve(schemas: dict, node):
    while isinstance(node, dict) and "$ref" in node:
        node = schemas[node["$ref"].split("/")[-1]]
    if isinstance(node, dict):
        for key in ("anyOf", "oneOf"):
            if key in node:
                real = [resolve(schemas, x) for x in node[key] if resolve(schemas, x).get("type") != "null"]
                if len(real) == 1:
                    return {**{k: v for k, v in node.items() if k != key}, **real[0]}
    return node


def scalar(spec: dict) -> dict | None:
    kinds = spec.get("type")
    kinds = [k for k in (kinds if isinstance(kinds, list) else [kinds]) if k != "null"]
    if not (len(kinds) == 1 and kinds[0] in ("string", "number", "integer", "boolean") or "enum" in spec and not kinds):
        return None
    out = {k: spec[k] for k in ("enum", "minimum", "maximum", "default", "description") if k in spec}
    out["type"] = kinds[0] if kinds else "string"
    return out


def api_settings(spec: dict, api: str) -> dict[str, dict]:
    schemas = spec["components"]["schemas"]
    op = spec["paths"][API[api]]["post"]
    body = resolve(schemas, op["requestBody"]["content"]["application/json"]["schema"])
    out = {}
    for p in op.get("parameters", []):
        p = resolve(schemas, p)
        if p.get("in") in ("query", "path") and p["name"] not in SKIP:
            s = scalar(resolve(schemas, p.get("schema", {})))
            if s:
                out[p["name"]] = {**s, "description": p.get("description", s.get("description", ""))}
    for key, value in body.get("properties", {}).items():
        if key in SKIP:
            continue
        value = resolve(schemas, value)
        if key == "voice_settings":
            for vk, vv in value.get("properties", {}).items():
                s = scalar(resolve(schemas, vv))
                if s:
                    out[vk] = s
        elif scalar(value):
            out[key] = scalar(value)
    return out


def list_models(text: str, spec: dict) -> dict[str, tuple[str, str]]:
    """model id -> (api, description) for every audio-from-words model in the 'Models overview' table."""
    schemas = spec["components"]["schemas"]
    def ids(api):
        body = resolve(schemas, spec["paths"][API[api]]["post"]["requestBody"]["content"]["application/json"]["schema"])
        return set(resolve(schemas, body["properties"]["model_id"]).get("enum") or ())
    sound, music = ids("sound"), ids("music")
    table = text.split("## Models overview", 1)[1].split("### Deprecated models", 1)[0]
    out = {}
    for line in table.splitlines():
        m = re.match(r"\|\s*`([a-z0-9_]+)`\s*\|(.*?)\|", line)
        if not m:
            continue
        mid, desc = m.group(1), m.group(2).strip()
        if mid in sound:
            out[mid] = ("sound", desc)
        elif mid in music:
            out[mid] = ("music", desc)
        elif (mid.startswith("eleven_") and "(Text to Voice)" not in desc and "(Speech to Speech)" not in desc
              and not re.search(r"realtime_|lipsync|text_to_sound|_ttv_|voice_changer", mid)):
            out[mid] = ("tts", desc)
    return out


def model_settings(spec: dict, model: str, api: str) -> dict[str, dict]:
    found = api_settings(spec, api)
    if api != "tts":
        return found
    drop = V4_NOT if model in V4 else {"clone_strength"}
    return {k: v for k, v in found.items() if k not in drop}


def param_type(doc: dict) -> str:
    if "enum" in doc:
        return "select"
    return {"string": "text"}.get(doc["type"], doc["type"])


def new_param(name: str, doc: dict) -> dict:
    p = {"label": name.replace("_", " ").capitalize(), "type": param_type(doc)}
    if "minimum" in doc:
        p["min"] = doc["minimum"]
    if "maximum" in doc:
        p["max"] = doc["maximum"]
    if "enum" in doc:
        p["options"] = [{"value": v, "label": v} for v in doc["enum"]]
    p["note"] = doc.get("description", "")
    return p


def update_params(old: dict, docs: dict[str, dict]) -> dict:
    params = {}
    for name, p in old.items():
        doc = docs.get(name)
        if doc is None:
            continue
        p = dict(p)
        if "enum" in doc:
            kept = [o for o in p.get("options", []) if o["value"] in doc["enum"]]
            seen = {o["value"] for o in kept}
            p["options"] = kept + [{"value": v, "label": v} for v in doc["enum"] if v not in seen]
        for mine, theirs in (("min", "minimum"), ("max", "maximum")):
            if theirs in doc:
                p[mine] = doc[theirs]
        params[name] = p
    for name, doc in docs.items():
        if name not in params and name != "language_code":  # its list of languages is hand-made
            params[name] = new_param(name, doc)
    return params


def scalar_toml(v) -> str:
    return json.dumps(v, ensure_ascii=False) if isinstance(v, str) else json.dumps(v)


def render(d: dict) -> str:
    lines = [f"{k} = {scalar_toml(v)}" for k, v in d.items() if not isinstance(v, dict)]
    for table in ("pricing", "general"):
        lines += ["", f"[{table}]"] + [f"{k} = {scalar_toml(v)}" for k, v in d[table].items()]
    for name, p in d["params"].items():
        lines += ["", f"[params.{name}]"]
        for k in ("label", "type", "default", "min", "max"):
            if k in p:
                lines.append(f"{k} = {scalar_toml(p[k])}")
        if "options" in p:
            lines.append("options = [")
            lines += [f"  {{ value = {scalar_toml(o['value'])}, label = {scalar_toml(o['label'])} }}," for o in p["options"]]
            lines.append("]")
        lines.append(f"note = {scalar_toml(p['note'])}")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--docs", help="folder with models.md and openapi.json; default: read elevenlabs.io")
    text, spec = read_docs(ap.parse_args().docs)
    models = list_models(text, spec)

    old = {}
    for f in sorted(OUT.glob("*.toml")):
        d = tomllib.loads(f.read_text(encoding="utf-8"))
        old[d["endpoint"].removeprefix("elevenlabs/")] = (f, d)
    for mid, (f, _) in old.items():
        if mid not in models:
            f.unlink()

    for mid, (api, desc) in models.items():
        if mid in old:
            f, d = old[mid]
        else:
            same = [d for _, d in old.values() if API_PATH[api] == d["general"].get("api_path", "")]
            if not same:
                sys.exit(f"{mid}: no {api} model here to start from")
            d = max(same, key=lambda x: len(x["params"]))
            f = OUT / f"{mid}.toml"
            d = {**d, "id": mid, "label": mid, "endpoint": f"elevenlabs/{mid}", "description": desc,
                 "pricing": {"note": UNPRICED}}
        d["params"] = update_params(d["params"], model_settings(spec, mid, api))
        f.write_text(render(d), encoding="utf-8")


if __name__ == "__main__":
    main()
