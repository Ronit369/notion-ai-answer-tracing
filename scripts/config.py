"""Read the OpenRouter API key from the environment.

The key is never stored in code, files in this repo, or logs. Set it once as a
Windows user environment variable named OPENROUTER_API_KEY, then restart any
terminal or app that needs to see it.
"""
import os

ENV_VAR = "OPENROUTER_API_KEY"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def get_openrouter_key():
    key = os.environ.get(ENV_VAR, "").strip()
    if not key:
        raise SystemExit(
            f"{ENV_VAR} is not set. Create a key at https://openrouter.ai/keys and set it "
            f"as a user environment variable, then open a new terminal."
        )
    return key


if __name__ == "__main__":
    # Reports only whether the key is present and its length, never the value.
    k = get_openrouter_key()
    print(f"{ENV_VAR} is set ({len(k)} characters, starts with {k[:6]!r}...)" if k.startswith("sk-or-")
          else f"{ENV_VAR} is set ({len(k)} characters) but does not start with 'sk-or-'; check it")
