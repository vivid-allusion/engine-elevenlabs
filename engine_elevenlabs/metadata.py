"""Identity constants. Standard library only.

The TUI imports this module, not ``engine.py``, so reading the provider's
display name never pulls in the provider's SDK.
"""

PROVIDER_NAME = "ElevenLabs"
PROVIDER_HOMEPAGE = "https://elevenlabs.io"
PLATFORM = "elevenlabs"
API_KEY_ENV_VAR = "ELEVENLABS_API_KEY"
API_KEY_PATTERN = r".+"

# Where ElevenLabs is reached and paid for: the global internet, not China only.
SERVICE_REGIONS = ("global",)
# Countries named in section 15 (Export Control) of https://elevenlabs.io/terms-of-use; the annexed regions of Ukraine are not countries.
REFUSED_COUNTRIES = ("BY", "CU", "IR", "KP", "RU", "SY")
