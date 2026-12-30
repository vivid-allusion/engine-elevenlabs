# engine-elevenlabs

The ElevenLabs engine for the host app: text to speech, sound effects and music.

One TOML per active text-to-speech model in `engine_elevenlabs/endpoints/AUD-Models/`
(`eleven_v4`, `eleven_v4_turbo`, `eleven_v3`, `eleven_v3_conversational`,
`eleven_multilingual_v2`, `eleven_flash_v2_5`, `eleven_flash_v2`). A run sends
`POST /v1/text-to-speech/{voice_id}?output_format=...` with the key as `xi-api-key`
and saves the sound file that comes back in the same response; there is nothing
to poll. Sound effects (`eleven_text_to_sound_v3`) post to
`/v1/sound-generation` the same way, and music (`music_v2_5`, `music_v2`) to
`/v1/music`, with the words as `prompt`. The key is `ELEVENLABS_API_KEY`.

```
python -m pytest -q
```

Two suites run: this engine's own tests, and the shared conformance suite
(`engine-conformance`). No test calls ElevenLabs.

Sound effects and the two music entries carry a price: $0.002 a second ($0.12
a minute) for sound effects, $0.0025 a second ($0.15 a minute) for music. The
seven speech entries do not, because ElevenLabs prices speech by the character,
which neither `base_cost` nor `cost_per_second` can hold.

The one video model is `eleven_lipsync_v1` (ElevenLabs Lipsync): a video, and optionally a new sound
as `audio_url`, go to `POST /v1/lipsync`; the job is polled and the synced `.mp4` saved.
