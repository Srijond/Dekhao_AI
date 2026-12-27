"""Workflows: steps the user showed once, kept under a name in workflows.json next to the settings.

A step is the sentence the user gave ("open chrome", "click Inbox"). Playing it back runs a quick command
at once and hands anything else to the model, exactly as when it was typed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dekhao.config import config_file

MAX_STEPS = 20
MAX_NAME = 40


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


@dataclass
class Learning:
    name: str
    steps: list[str] = field(default_factory=list)


class Workflows:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_file().with_name("workflows.json")

    def all(self) -> dict[str, list[str]]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return {str(name): [str(s) for s in steps] for name, steps in data.items()}

    def find(self, name: str) -> tuple[str, list[str]] | None:
        return next(((n, steps) for n, steps in self.all().items() if _key(n) == _key(name)), None)

    def save(self, name: str, steps: list[str]) -> None:
        kept = {n: s for n, s in self.all().items() if _key(n) != _key(name)}
        self._write({**kept, " ".join(name.split()): list(steps)})

    def delete(self, name: str) -> bool:
        kept = {n: s for n, s in self.all().items() if _key(n) != _key(name)}
        if len(kept) == len(self.all()):
            return False
        self._write(kept)
        return True

    def _write(self, data: dict[str, list[str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        os.replace(new, self.path)  # a crash half-way leaves the old file whole


def numbered(steps: list[str]) -> str:
    return "\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1))
