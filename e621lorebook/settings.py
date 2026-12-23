"""Settings, stored as JSON in the data folder. The API key never leaves the server side."""

import json
import os
from pathlib import Path

DEFAULTS = {
    "username": "",
    "interval": 1.0,

    "base_url": "https://openrouter.ai/api/v1",
    "api_key": "",
    "model": "",
    "temperature": 0.2,
    "max_tokens": 8000,
    "timeout": 300,

    "batch_pages": 20,
    "batch_tokens": 20000,

    "prompt": "",            # empty means the built-in prompt
    "accuracy_rules": True,
    "ask_source": False,
    "max_words": 0,          # 0 means no limit

    "max_keys": 24,
    "min_key_length": 3,
    "plurals": True,

    "position": 0,
    "depth": 4,
    "role": 0,
    "prevent_recursion": True,
    "whole_words": True,
    "source_line": False,
    "context_size": 16384,
}
LIMITS = {
    "interval": (1.0, 60), "temperature": (0, 2), "max_tokens": (256, 200000), "timeout": (10, 3600),
    "batch_pages": (1, 100), "batch_tokens": (500, 1000000), "max_words": (0, 5000), "max_keys": (3, 100),
    "min_key_length": (2, 10), "position": (0, 6), "depth": (0, 1000), "role": (0, 2),
    "context_size": (1024, 10000000),
}


class Settings:
    def __init__(self, path):
        self.path = Path(path)
        self.values = dict(DEFAULTS)
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text("utf-8"))
            except ValueError as e:
                raise SystemExit(f"{self.path} is not valid JSON ({e}). Fix or delete it, then start again.") from e
            self.values.update({k: v for k, v in saved.items() if k in DEFAULTS})

    def __getitem__(self, name):
        return self.values[name]

    def update(self, changes):
        new = dict(self.values)
        for name, value in changes.items():
            if name not in DEFAULTS:
                continue
            default = DEFAULTS[name]
            try:
                if isinstance(default, bool):
                    value = bool(value)
                elif isinstance(default, (int, float)):
                    low, high = LIMITS[name]
                    value = min(max(type(default)(float(value)), low), high)
                else:
                    value = str(value).strip()
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"{name.replace('_', ' ')} must be a number") from None
            new[name] = value
        self.values = new
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        # The file holds an API key, so only this user may read it.
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(self.values, f, indent=2)
        os.replace(temporary, self.path)

    def public(self):
        shown = {k: v for k, v in self.values.items() if k != "api_key"}
        shown["has_api_key"] = bool(self.values["api_key"])
        return shown
