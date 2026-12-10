# Load the repo's .env (if any) into the environment for tests, so the live LLM
# test can run with `python -m pytest -q -m live`. Real environment variables win.
import os
from pathlib import Path

import pytest

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

if ENV_FILE.exists():
    for line in ENV_FILE.read_text().splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key and not key.startswith("#") and value:
            os.environ.setdefault(key, value)



@pytest.fixture(autouse=True)
def empty_compile_cache():
    """Each test starts with a cold rule compile cache: tests reuse rule texts with different fake LLMs."""
    from app import compiler
    compiler.clear_cache()
    yield
    compiler.clear_cache()
