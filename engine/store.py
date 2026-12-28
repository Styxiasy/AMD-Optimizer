"""Tiny JSON state store with atomic writes."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


class StateStore:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "state.json"

    def load(self):
        empty = {
            "safety": None,
            "profiles": [],
            "games": [],
            "benchmarks": [],
            "auto_result": None,
            "version": 1,
        }
        if not self.path.is_file():
            return empty
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return empty
            empty.update(data)
            if not isinstance(empty.get("profiles"), list):
                empty["profiles"] = []
            if not isinstance(empty.get("games"), list):
                empty["games"] = []
            if not isinstance(empty.get("benchmarks"), list):
                empty["benchmarks"] = []
            return empty
        except Exception:
            # Keep the bad file for inspection, then start fresh.
            try:
                backup = self.path.with_name(f"state.corrupt-{int(time.time())}.json")
                os.replace(self.path, backup)
            except OSError:
                pass
            return empty

    def save(self, state):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        text = json.dumps(state, indent=2, ensure_ascii=False)
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, self.path)
