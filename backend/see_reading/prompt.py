"""Prompt and response schema for the reading model.

They come from a private project and this repository is public, so they are not
committed. Put the file at see_reading/prompt.json (git-ignored), or point
SEE_PROMPT_FILE at it. Keys: prompt_version, system_prompt, user_text,
response_schema. Without it the server runs, but photo reading reports an error.
"""

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional


@lru_cache(maxsize=1)
def load_prompt() -> dict:
    path = os.environ.get("SEE_PROMPT_FILE") or Path(__file__).parent / "prompt.json"
    return json.loads(Path(path).read_text(encoding="utf-8"))


def prompt_version() -> Optional[str]:
    try:
        return load_prompt()["prompt_version"]
    except (OSError, ValueError, KeyError):
        return None
