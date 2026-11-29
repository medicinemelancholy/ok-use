"""Small JSON settings store in the user's config folder (holds the HTTP bearer token)."""
from __future__ import annotations

import json
import os
from pathlib import Path

PATH = Path(os.environ.get('APPDATA', Path.home())) / 'ok-use' / 'settings.json'


def load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save(data: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
