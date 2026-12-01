"""Opt-in local usage history: one JSON line per recording plus its audio, never uploaded."""

from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Callable

VERSION = "2.6.0"  # keep in step with installer/VoxKey.iss


class UsageHistory:
    def __init__(self, root: Path, enabled: Callable[[], bool], speech=None, logger=None):
        self.root, self.enabled, self.speech, self.logger = root, enabled, speech, logger
        self._commit = None

    def _git_commit(self) -> str | None:
        if self._commit is None:
            try:
                out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent,
                                     capture_output=True, text=True, timeout=2)
                self._commit = out.stdout.strip() if out.returncode == 0 else ""
            except Exception:
                self._commit = ""
        return self._commit or None

    def record(self, audio_path: Path, app: str | None, entry: dict) -> None:
        """Never raises: history must not break dictation."""
        try:
            if not self.enabled():
                return
            now = datetime.now().astimezone()
            folder = self.root / now.strftime("%Y-%m")
            folder.mkdir(parents=True, exist_ok=True)
            audio = f"{now:%Y-%m-%d_%H%M%S_%f}.wav"
            try:
                shutil.copyfile(audio_path, folder / audio)
            except OSError:
                audio = None
            command = entry.get("command")
            row = {
                "timestamp": now.isoformat(timespec="milliseconds"), "app": app,
                "audio": f"{folder.name}/{audio}" if audio else None,
                **entry, "command": dataclasses.asdict(command) if command else None,
                "speech_model": getattr(self.speech, "model_name", None), "device": getattr(self.speech, "device", None),
                "version": VERSION, "commit": self._git_commit(),
            }
            with open(folder / f"{now:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        except Exception:
            if self.logger:
                self.logger.exception("Could not save usage history")
