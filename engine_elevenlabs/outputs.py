"""Saving generated artifacts: naming, extension and an atomic write.

Split out of ``engine.py`` so the batch loop stays about control flow.

A file is written under a hidden ``.part`` name and renamed only once it is
complete, so an interrupted write never leaves a half file that looks finished.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

DEFAULT_EXTENSIONS = {"image": ".png", "video": ".mp4", "text": ".txt", "audio": ".mp3"}


def default_extension(profile: dict, media_type: str) -> str:
    """Extension of the file a run saves.

    ElevenLabs sends the bytes of the ``output_format`` that was asked for, named
    by its codec: ``wav_44100`` is a WAV, ``mp3_44100_128`` an MP3.
    """
    output_format = str((profile.get("parameters") or {}).get("output_format") or "")
    codec = output_format.split("_")[0].lower()
    # "auto" names no codec; ElevenLabs answers it with MP3 for the music models.
    if codec == "auto":
        return ".mp3"
    if codec.isalnum():
        return f".{codec}"
    return DEFAULT_EXTENSIONS.get(media_type, ".png")


def output_name(stem: str, idx: int, suffix: str = "") -> str:
    """``<timestamp>-<stem>-<idx><suffix>`` — the fleet's sortable name."""
    timestamp = datetime.now().strftime("%y%m%d_%H%M%S")
    return f"{timestamp}-{stem}-{idx}{suffix}"


def save_file(dest_dir: Path, data: bytes, ext: str, stem: str, idx: int) -> Path:
    """Write ``data`` into ``dest_dir`` and return the finished file."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    base = output_name(stem, idx)
    staged = dest_dir / f".{base}{ext}.part"
    final = dest_dir / f"{base}{ext}"
    with open(staged, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    staged.replace(final)
    return final
