"""Identity constants. Standard library only.

The TUI imports this module, not ``engine.py``, so reading the provider's
display name never pulls in the provider's SDK.
"""

PROVIDER_NAME = "ElevenLabs"
PROVIDER_HOMEPAGE = "https://elevenlabs.io"
PLATFORM = "elevenlabs"
API_KEY_ENV_VAR = "ELEVENLABS_API_KEY"
API_KEY_PATTERN = r".+"
