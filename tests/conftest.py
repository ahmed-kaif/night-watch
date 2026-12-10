# Load the repo's .env (if any) into the environment for tests, so the live LLM
# test can run with `python -m pytest -q -k live`. Real environment variables win.
import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

if ENV_FILE.exists():
    for line in ENV_FILE.read_text().splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key and not key.startswith("#") and value:
            os.environ.setdefault(key, value)
