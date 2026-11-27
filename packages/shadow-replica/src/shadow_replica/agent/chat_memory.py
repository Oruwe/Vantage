"""SQLite-backed conversation memory for the manager agent.

Scopes conversations per-manager via a stable hash of the `vsm_...` bearer
token. Enforces caps: 50 turns per conversation, 10 conversations per manager
(auto-prune oldest). The schema is deliberately small — this is a session
memory, not a knowledge base.
"""
from __future__ import annotations

import hashlib
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlmodel import Field, Session, SQLModel, create_engine, select, delete
from sqlalchemy.pool import QueuePool

from vantage.schemas import ChatConversation as PydanticChatConversation, ChatTurn as PydanticChatTurn

from shadow_replica.storage.migrations import migrate

_MAX_TURNS_PER_CONVO = 50
_MAX_CONVOS_PER_MANAGER = 10


def hash_manager_token(token: str) -> str:
    """Stable, non-reversible identifier for a manager token.

    Used as the partitioning key so one manager can never read another's thread
    even if conversation IDs collide. We never store the raw token.
    """
    return hashlib.sha256(("vantage-manager:" + (token or "")).encode("utf-8")).hexdigest()[:32]


# ── SQLModel table definitions ────────────────────────────────────────────────

class ChatConversationTable(SQLModel, table=True):
    """Database table for chat conversations."""
    __tablename__ = "conversations"

    conversation_id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    manager_token_hash: str = Field(index=True)
    title: str = Field(default="")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_turn_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    turn_count: int = Field(default=0)
    model_used: str = Field(default="unknown")


class ChatTurnTable(SQLModel, table=True):
    """Database table for chat turns."""
    __tablename__ = "conversation_turns"

    turn_id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    conversation_id: str = Field(foreign_key="conversations.conversation_id", index=True)
    role: str
    content: str = ""
    tool_name: str = Field(default="")
    tool_call_id: str = Field(default="")
    tool_input_json: str = Field(default="")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    seq: int = Field(default=0)


# ── Conversion helpers ────────────────────────────────────────────────────────

def _convo_to_pydantic(c: ChatConversationTable) -> PydanticChatConversation:
    return PydanticChatConversation(
        conversation_id=c.conversation_id,
        manager_token_hash=c.manager_token_hash,
        title=c.title or "",
        created_at=c.created_at,
        last_turn_at=c.last_turn_at,
        turn_count=c.turn_count,
        model_used=c.model_used or "unknown",
    )


def _turn_to_pydantic(t: ChatTurnTable) -> PydanticChatTurn:
    return PydanticChatTurn(
        turn_id=t.turn_id,
        conversation_id=t.conversation_id,
        role=t.role,
        content=t.content or "",
        tool_name=t.tool_name or "",
        tool_call_id=t.tool_call_id or "",
        tool_input_json=t.tool_input_json or "",
        created_at=t.created_at,
    )


# ── ChatMemory ───────────────────────────────────────────────────────────────


class ChatMemory:
    def __init__(self, db_path: Path | str, pool_size: int = 5, max_overflow: int = 10) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # Run migrations (idempotent) before any schema operations.
        migrate(self._path)
        self._engine = create_engine(
            f"sqlite:///{self._path}",
            echo=False,
            poolclass=QueuePool,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,
            connect_args={
                "check_same_thread": False,
                "timeout": 30,
                "isolation_level": None,
            },
        )
        SQLModel.metadata.create_all(self._engine)

    def close(self) -> None:
        """Dispose of the engine to release all connections."""
        self._engine.dispose()

    # ── Conversation lifecycle ─────────────────────────────────────────────────

    def get_or_create(
        self,
        manager_token_hash: str,
        conversation_id: str | None = None,
        title_seed: str = "",
    ) -> PydanticChatConversation:
        with self._lock:
            with Session(self._engine, expire_on_commit=False) as session:
                if conversation_id:
                    row = session.exec(
                        select(ChatConversationTable).where(
                            ChatConversationTable.conversation_id == conversation_id,
                            ChatConversationTable.manager_token_hash == manager_token_hash,
                        )
                    ).first()
                    if row is not None:
                        return _convo_to_pydantic(row)
                convo = ChatConversationTable(
                    manager_token_hash=manager_token_hash,
                    title=_title_from_seed(title_seed),
                    model_used="unknown",
                )
                session.add(convo)
                session.commit()
                self._prune_old_conversations(session, manager_token_hash)
                return _convo_to_pydantic(convo)

    def list_conversations(self, manager_token_hash: str, limit: int = 20) -> list[PydanticChatConversation]:
        with self._lock:
            with Session(self._engine) as session:
                rows = session.exec(
                    select(ChatConversationTable)
                    .where(ChatConversationTable.manager_token_hash == manager_token_hash)
                    .order_by(ChatConversationTable.last_turn_at.desc())
                    .limit(max(1, min(limit, 100)))
                ).all()
                return [_convo_to_pydantic(r) for r in rows]

    def delete_conversation(self, manager_token_hash: str, conversation_id: str) -> bool:
        with self._lock:
            with Session(self._engine) as session:
                cur = session.exec(
                    delete(ChatConversationTable).where(
                        ChatConversationTable.conversation_id == conversation_id,
                        ChatConversationTable.manager_token_hash == manager_token_hash,
                    )
                )
                return cur.rowcount > 0

    # ── Turns ───────────────────────────────────────────────────────────────────

    def append_turn(
        self,
        conversation_id: str,
        role: str,
        content: str,
        tool_name: str = "",
        tool_call_id: str = "",
        tool_input_json: str = "",
    ) -> PydanticChatTurn:
        with self._lock:
            with Session(self._engine, expire_on_commit=False) as session:
                seq_row = session.exec(
                    select(ChatTurnTable.seq).where(ChatTurnTable.conversation_id == conversation_id).order_by(ChatTurnTable.seq.desc())
                ).first()
                seq = (int(seq_row) + 1) if seq_row else 1

                turn = ChatTurnTable(
                    conversation_id=conversation_id,
                    role=role,
                    content=content,
                    tool_name=tool_name,
                    tool_call_id=tool_call_id,
                    tool_input_json=tool_input_json,
                    seq=seq,
                )
                session.add(turn)

                # Update conversation last_turn_at and turn_count
                convo = session.get(ChatConversationTable, conversation_id)
                if convo:
                    convo.last_turn_at = datetime.now(timezone.utc)
                    convo.turn_count += 1
                    session.add(convo)

                self._prune_old_turns(session, conversation_id)
                session.commit()
                # Object is still accessible with expire_on_commit=False
                return _turn_to_pydantic(turn)

    def list_turns(self, conversation_id: str, limit: int | None = None) -> list[PydanticChatTurn]:
        with self._lock:
            with Session(self._engine) as session:
                q = select(ChatTurnTable).where(ChatTurnTable.conversation_id == conversation_id).order_by(ChatTurnTable.seq.asc())
                if limit is not None:
                    q = q.limit(max(1, limit))
                rows = session.exec(q).all()
                return [_turn_to_pydantic(r) for r in rows]

    def update_title_if_blank(self, conversation_id: str, title: str) -> None:
        if not title:
            return
        with self._lock:
            with Session(self._engine) as session:
                convo = session.get(ChatConversationTable, conversation_id)
                if convo and (not convo.title or convo.title == ""):
                    convo.title = _title_from_seed(title)
                    session.add(convo)
                    session.commit()

    # ── Pruning ───────────────────────────────────────────────────────────────

    def _prune_old_conversations(self, session: Session, manager_token_hash: str) -> None:
        rows = session.exec(
            select(ChatConversationTable)
            .where(ChatConversationTable.manager_token_hash == manager_token_hash)
            .order_by(ChatConversationTable.last_turn_at.desc())
        ).all()
        if len(rows) <= _MAX_CONVOS_PER_MANAGER:
            return
        kill = [r.conversation_id for r in rows[_MAX_CONVOS_PER_MANAGER:]]
        session.exec(delete(ChatConversationTable).where(ChatConversationTable.conversation_id.in_(kill)))
        session.commit()

    def _prune_old_turns(self, session: Session, conversation_id: str) -> None:
        rows = session.exec(
            select(ChatTurnTable)
            .where(ChatTurnTable.conversation_id == conversation_id)
            .order_by(ChatTurnTable.seq.asc())
        ).all()
        if len(rows) <= _MAX_TURNS_PER_CONVO:
            return
        kill = [r.turn_id for r in rows[: len(rows) - _MAX_TURNS_PER_CONVO]]
        session.exec(delete(ChatTurnTable).where(ChatTurnTable.turn_id.in_(kill)))
        session.commit()


def _title_from_seed(seed: str) -> str:
    s = (seed or "").strip().splitlines()[0] if seed else ""
    return s[:80]


# For backward compatibility with tests that import these
ChatConversation = ChatConversationTable
ChatTurn = ChatTurnTable