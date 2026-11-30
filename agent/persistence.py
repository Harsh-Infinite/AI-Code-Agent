from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from client.response import TokenUsage
from config.loader import get_data_dir

# Session and checkpoint ids become file names; allow nothing that could escape the folder.
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@dataclass
class SessionSnapshot:
    session_id: str
    created_at: datetime
    updated_at: datetime
    turn_count: int
    messages: list[dict[str, Any]]
    total_usage: TokenUsage

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "turn_count": self.turn_count,
            "messages": self.messages,
            "total_usage": self.total_usage.__dict__,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionSnapshot:
        return cls(
            session_id=data["session_id"],
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            turn_count=data["turn_count"],
            messages=data["messages"],
            total_usage=TokenUsage(**data["total_usage"]),
        )


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Write to a temp file in the same folder, then rename: a crash never leaves half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class PersistenceManager:
    def __init__(self):
        self.data_dir = get_data_dir()
        self.sessions_dir = self.data_dir / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoints_dir = self.data_dir / "checkpoints"
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.sessions_dir, 0o700)
        os.chmod(self.checkpoints_dir, 0o700)

    @staticmethod
    def _path(folder: Path, item_id: str) -> Path | None:
        if not _SAFE_ID.match(item_id or ""):
            return None
        return folder / f"{item_id}.json"

    @staticmethod
    def _load(path: Path | None) -> SessionSnapshot | None:
        if path is None or not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as fp:
            return SessionSnapshot.from_dict(json.load(fp))

    def save_session(self, snapshot: SessionSnapshot) -> None:
        path = self._path(self.sessions_dir, snapshot.session_id)
        if path is None:
            raise ValueError(f"Invalid session id: {snapshot.session_id!r}")
        _atomic_write_json(path, snapshot.to_dict())

    def load_session(self, session_id: str) -> SessionSnapshot | None:
        return self._load(self._path(self.sessions_dir, session_id))

    def list_sessions(self) -> list[dict[str, Any]]:
        sessions = []
        for file_path in self.sessions_dir.glob("*.json"):
            try:
                with open(file_path, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
            except (OSError, json.JSONDecodeError):
                continue  # skip a corrupt or unreadable file instead of failing the listing
            sessions.append(
                {
                    "session_id": data["session_id"],
                    "created_at": data["created_at"],
                    "updated_at": data["updated_at"],
                    "turn_count": data["turn_count"],
                }
            )

        sessions.sort(key=lambda x: x["updated_at"], reverse=True)
        return sessions

    def save_checkpoint(self, snapshot: SessionSnapshot) -> str:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        checkpoint_id = f"{snapshot.session_id}_{timestamp}"
        path = self._path(self.checkpoints_dir, checkpoint_id)
        if path is None:
            raise ValueError(f"Invalid session id: {snapshot.session_id!r}")
        _atomic_write_json(path, snapshot.to_dict())
        return checkpoint_id

    def load_checkpoint(self, checkpoint_id: str) -> SessionSnapshot | None:
        return self._load(self._path(self.checkpoints_dir, checkpoint_id))
