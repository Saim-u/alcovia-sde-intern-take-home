"""In-memory data store. Reads the original data files and never writes to them."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ACTION_LOG = ROOT / "actions_log.jsonl"

DATA_FILES = (
    "students",
    "parents",
    "coaches",
    "roadmaps",
    "sessions",
    "progress_logs",
    "faqs",
    "meta",
)


def _read(name: str) -> Any:
    with (DATA_DIR / f"{name}.json").open(encoding="utf-8") as fh:
        return json.load(fh)


class Store:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Reload the original dataset and clear all in-memory changes and the log."""
        self.students: list[dict] = copy.deepcopy(_read("students"))
        self.parents: list[dict] = copy.deepcopy(_read("parents"))
        self.coaches: list[dict] = copy.deepcopy(_read("coaches"))
        self.roadmaps: list[dict] = copy.deepcopy(_read("roadmaps"))
        self.sessions: list[dict] = copy.deepcopy(_read("sessions"))
        self.progress_logs: list[dict] = copy.deepcopy(_read("progress_logs"))
        self.faqs: list[dict] = copy.deepcopy(_read("faqs"))
        self.meta: dict = copy.deepcopy(_read("meta"))
        self.tasks: list[dict] = []
        self.feedback: list[dict] = []
        self.reschedule_counts: dict[tuple[str, int, int], int] = {}
        self._task_seq = 0
        self._feedback_seq = 0
        ACTION_LOG.write_text("", encoding="utf-8")

    def next_task_id(self) -> str:
        self._task_seq += 1
        return f"T-{self._task_seq:04d}"

    def next_feedback_id(self) -> str:
        self._feedback_seq += 1
        return f"FB-{self._feedback_seq:04d}"

    def append_action(self, entry: dict) -> None:
        with ACTION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
