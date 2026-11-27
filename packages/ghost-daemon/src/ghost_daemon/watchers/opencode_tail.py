from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from vantage.schemas import Turn
from ghost_daemon.concurrency import get_lock

logger = logging.getLogger(__name__)

_MAX_EXCERPT = 800
_ROLES = frozenset({"user", "assistant", "tool_use", "tool_result", "system", "idle"})


@dataclass
class SessionState:
    """Tracks the last-read position for an Open Code session."""
    session_id: str
    last_seq: int = 0


class OpenCodeTailer:
    """Reads new turns from Open Code's SQLite database.

    Open Code stores sessions in ~/.local/share/opencode/opencode.db with tables:
    - session_v2: session metadata (id, project_id, directory, title, etc.)
    - session_message: messages per session (id, session_id, type, seq, time_created, data)
    - session_part: content parts for messages (message_id, session_id, ordinal, type, data)
    """

    def __init__(self, state_dir: Path) -> None:
        self._state_dir = state_dir
        self._db_path = Path.home() / ".local" / "share" / "opencode" / "opencode.db"
        self._states: dict[str, SessionState] = {}
        self._state_file = state_dir / "opencode_offsets.json"
        self._load_states()

    def _get_connection(self) -> sqlite3.Connection:
        """Get a read-only connection to the Open Code database."""
        conn = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def _load_states(self) -> None:
        if not self._state_file.exists():
            return
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            for entry in data:
                self._states[entry["session_id"]] = SessionState(
                    session_id=entry["session_id"],
                    last_seq=entry["last_seq"],
                )
        except Exception as exc:
            logger.warning("Could not load Open Code offset state: %s", exc)

    def _save_states(self) -> None:
        self._state_dir.mkdir(parents=True, exist_ok=True)
        try:
            data = [
                {"session_id": s.session_id, "last_seq": s.last_seq}
                for s in self._states.values()
            ]
            self._state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not save Open Code offset state: %s", exc)

    def _get_session_dirs(self) -> dict[str, str]:
        """Get mapping of session_id -> project directory from session_v2."""
        session_dirs = {}
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "SELECT id, directory FROM session_v2 WHERE directory IS NOT NULL AND directory != ''"
                )
                for row in cursor:
                    session_dirs[row["id"]] = row["directory"]
        except Exception as exc:
            logger.warning("Could not read Open Code session directories: %s", exc)
        return session_dirs

    async def tail_recent(self, session_id: str, n: int = 40) -> list[Turn]:
        """Return up to n most-recent turns for a session without advancing the offset."""
        lock = get_lock(self._state_dir / f"opencode_{session_id}.lock")
        async with lock:
            return self._tail_recent_sync(session_id, n)

    def _tail_recent_sync(self, session_id: str, n: int) -> list[Turn]:
        try:
            with self._get_connection() as conn:
                # Get messages for this session, ordered by sequence
                cursor = conn.execute(
                    """
                    SELECT id, type, seq, time_created, data
                    FROM session_message
                    WHERE session_id = ?
                    ORDER BY seq ASC
                    """,
                    (session_id,),
                )
                messages = [dict(row) for row in cursor.fetchall()]

            if not messages:
                return []

            # Get parts for all messages
            message_ids = [m["id"] for m in messages]
            placeholders = ",".join("?" * len(message_ids))
            parts_by_msg: dict[str, list[dict]] = {}

            try:
                with self._get_connection() as conn:
                    cursor = conn.execute(
                        f"""
                        SELECT message_id, ordinal, type, data
                        FROM session_part
                        WHERE message_id IN ({placeholders})
                        ORDER BY message_id, ordinal
                        """,
                        message_ids,
                    )
                    for row in cursor:
                        mid = row["message_id"]
                        if mid not in parts_by_msg:
                            parts_by_msg[mid] = []
                        parts_by_msg[mid].append(dict(row))
            except Exception as exc:
                logger.warning("Could not read Open Code session parts: %s", exc)

            # Parse messages and parts into Turn objects
            turns: list[Turn] = []
            for msg in messages:
                turn = self._parse_message(msg, parts_by_msg.get(msg["id"], []))
                if turn:
                    turns.append(turn)

            return turns[-n:]

        except Exception as exc:
            logger.warning("Could not tail Open Code session %s: %s", session_id, exc)
            return []

    async def read_new_turns(self, session_id: str) -> list[Turn]:
        """Read new turns since last read, advancing the offset."""
        lock = get_lock(self._state_dir / f"opencode_{session_id}.lock")
        async with lock:
            return self._read_new_turns_sync(session_id)

    def _read_new_turns_sync(self, session_id: str) -> list[Turn]:
        state = self._states.get(session_id)
        if not state:
            state = SessionState(session_id=session_id, last_seq=0)
            self._states[session_id] = state

        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    """
                    SELECT id, type, seq, time_created, data
                    FROM session_message
                    WHERE session_id = ? AND seq > ?
                    ORDER BY seq ASC
                    """,
                    (session_id, state.last_seq),
                )
                messages = [dict(row) for row in cursor.fetchall()]

            if not messages:
                return []

            # Get parts for all messages
            message_ids = [m["id"] for m in messages]
            placeholders = ",".join("?" * len(message_ids))
            parts_by_msg: dict[str, list[dict]] = {}

            try:
                with self._get_connection() as conn:
                    cursor = conn.execute(
                        f"""
                        SELECT message_id, ordinal, type, data
                        FROM session_part
                        WHERE message_id IN ({placeholders})
                        ORDER BY message_id, ordinal
                        """,
                        message_ids,
                    )
                    for row in cursor:
                        mid = row["message_id"]
                        if mid not in parts_by_msg:
                            parts_by_msg[mid] = []
                        parts_by_msg[mid].append(dict(row))
            except Exception as exc:
                logger.warning("Could not read Open Code session parts: %s", exc)

            # Parse messages and parts into Turn objects
            turns: list[Turn] = []
            max_seq = state.last_seq
            for msg in messages:
                turn = self._parse_message(msg, parts_by_msg.get(msg["id"], []))
                if turn:
                    turns.append(turn)
                if msg["seq"] > max_seq:
                    max_seq = msg["seq"]

            state.last_seq = max_seq
            self._save_states()
            return turns

        except Exception as exc:
            logger.warning("Could not read new Open Code turns for %s: %s", session_id, exc)
            return []

    def _parse_message(self, msg: dict, parts: list[dict]) -> Turn | None:
        """Parse an Open Code message and its parts into a Turn."""
        msg_type = msg.get("type", "")
        if msg_type not in _ROLES:
            return None

        # Extract content from parts
        content_parts: list[str] = []
        tool_name: str | None = None

        for part in parts:
            part_type = part.get("type", "")
            try:
                data = json.loads(part.get("data", "{}"))
            except json.JSONDecodeError:
                continue

            if part_type == "text":
                content_parts.append(data.get("text", ""))
            elif part_type == "tool":
                tool_name = data.get("name") or data.get("id")
                state = data.get("state", {})
                if state.get("status") == "completed":
                    input_data = state.get("input", {})
                    content_parts.append(f"[tool: {tool_name}] {json.dumps(input_data)[:200]}")
                else:
                    content_parts.append(f"[tool: {tool_name}]")

        content = " ".join(content_parts).strip()
        if not content:
            # Fallback to message data
            try:
                msg_data = json.loads(msg.get("data", "{}"))
                if msg_type == "user":
                    content = msg_data.get("text", "")
                elif msg_type == "assistant":
                    content = msg_data.get("content", [{}])[0].get("text", "") if msg_data.get("content") else ""
                elif msg_type == "idle":
                    content = f"[idle: {msg_data.get('outcome', 'unknown')}]"
            except json.JSONDecodeError:
                pass

        if not content:
            return None

        # Map Open Code types to our roles
        role_map = {
            "user": "user",
            "assistant": "assistant",
            "tool_use": "tool_use",
            "tool_result": "tool_result",
            "system": "system",
            "idle": "system",
        }
        role = role_map.get(msg_type, "system")

        # Parse timestamp (milliseconds since epoch)
        ts: datetime | None = None
        ts_raw = msg.get("time_created")
        if isinstance(ts_raw, (int, float)):
            try:
                ts = datetime.fromtimestamp(ts_raw / 1000.0)
            except (ValueError, OSError):
                pass

        return Turn(
            role=role,
            content_excerpt=content[:_MAX_EXCERPT],
            tool_name=tool_name,
            timestamp=ts,
        )

    def list_sessions(self) -> list[str]:
        """List all session IDs from the database."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("SELECT id FROM session_v2")
                return [row["id"] for row in cursor.fetchall()]
        except Exception as exc:
            logger.warning("Could not list Open Code sessions: %s", exc)
            return []


# Aider chat history parser (for --chat-history-file JSONL format)
class AiderTailer:
    """Reads turns from Aider's chat history JSONL file.

    Aider stores chat history in a JSONL file specified by --chat-history-file.
    Each line is a JSON object with role, content, etc.
    """

    def __init__(self, state_dir: Path) -> None:
        self._state_dir = state_dir
        self._states: dict[Path, int] = {}  # path -> offset
        self._state_file = state_dir / "aider_offsets.json"
        self._load_states()

    def _load_states(self) -> None:
        if not self._state_file.exists():
            return
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            for entry in data:
                self._states[Path(entry["path"])] = entry["offset"]
        except Exception as exc:
            logger.warning("Could not load Aider offset state: %s", exc)

    def _save_states(self) -> None:
        self._state_dir.mkdir(parents=True, exist_ok=True)
        try:
            data = [
                {"path": str(p), "offset": off}
                for p, off in self._states.items()
            ]
            self._state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not save Aider offset state: %s", exc)

    def _stat(self, path: Path) -> tuple[int, int, float]:
        s = path.stat()
        inode = s.st_ino
        if inode == 0:
            inode = int(s.st_ctime * 1_000_000) & 0xFFFFFFFF
        return inode, s.st_size, s.st_mtime

    def _is_reset(self, path: Path, stored_offset: int) -> bool:
        try:
            inode, size, mtime = self._stat(path)
        except OSError:
            return False
        if size < stored_offset:
            logger.info("Aider history file truncated: %s", path.name)
            return True
        return False

    def _ensure_state(self, path: Path) -> int:
        if path not in self._states or self._is_reset(path, self._states[path]):
            self._states[path] = 0
        return self._states[path]

    async def tail_recent(self, jsonl_path: Path, n: int = 40) -> list[Turn]:
        lock = get_lock(jsonl_path)
        async with lock:
            return self._tail_recent_sync(jsonl_path, n)

    def _tail_recent_sync(self, jsonl_path: Path, n: int) -> list[Turn]:
        if not jsonl_path.exists():
            return []
        turns: list[Turn] = []
        try:
            with open(jsonl_path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    turn = self._parse_turn(line)
                    if turn:
                        turns.append(turn)
        except OSError as exc:
            logger.warning("Could not tail Aider history file %s: %s", jsonl_path.name, exc)
        return turns[-n:]

    async def read_new_turns(self, jsonl_path: Path) -> list[Turn]:
        lock = get_lock(jsonl_path)
        async with lock:
            return self._read_new_turns_sync(jsonl_path)

    def _read_new_turns_sync(self, jsonl_path: Path) -> list[Turn]:
        if not jsonl_path.exists():
            return []
        state = self._ensure_state(jsonl_path)
        turns: list[Turn] = []
        try:
            with open(jsonl_path, encoding="utf-8", errors="replace") as f:
                f.seek(state)
                for line in f:
                    turn = self._parse_turn(line)
                    if turn:
                        turns.append(turn)
                new_offset = f.tell()
            self._states[jsonl_path] = new_offset
            self._save_states()
        except OSError as exc:
            logger.warning("Could not read Aider history file %s: %s", jsonl_path.name, exc)
        return turns

    def _parse_turn(self, line: str) -> Turn | None:
        line = line.strip()
        if not line:
            return None
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            return None

        # Aider chat history format
        role = data.get("role", "")
        if role not in _ROLES:
            # Map Aider roles
            role_map = {"user": "user", "assistant": "assistant", "system": "system"}
            role = role_map.get(role, "system")

        content = data.get("content", "")
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, dict):
                    btype = block.get("type", "")
                    if btype == "text":
                        parts.append(block.get("text", ""))
                    elif btype == "tool_use":
                        parts.append(f"[tool: {block.get('name', '')}]")
                elif isinstance(block, str):
                    parts.append(block)
            content = " ".join(parts)

        if not isinstance(content, str) or not content.strip():
            return None

        tool_name: str | None = None
        if role == "tool_use":
            tool_name = data.get("name") or data.get("tool_name")

        ts: datetime | None = None
        ts_raw = data.get("timestamp") or data.get("ts") or data.get("created_at")
        if isinstance(ts_raw, str):
            try:
                ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            except ValueError:
                pass

        return Turn(
            role=role,
            content_excerpt=content[:_MAX_EXCERPT],
            tool_name=tool_name,
            timestamp=ts,
        )