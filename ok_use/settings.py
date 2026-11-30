"""Small JSON settings store in the user's config folder (HTTP bearer token, update preferences and state)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

PATH = Path(os.environ.get('APPDATA', Path.home())) / 'ok-use' / 'settings.json'


def load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save(data: dict):
    """Write atomically: several processes (bridges, the server) read this file at any time."""
    PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=PATH.parent, prefix='settings.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, PATH)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
