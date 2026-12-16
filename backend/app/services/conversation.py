"""Transactional persistence operations for bounded chat conversations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database.runtime import DatabaseRuntime
from app.models.conversations import Conversation, ConversationMessage


class ConversationUnavailableError(LookupError):
    """A conversation does not exist or is no longer available."""


class DuplicateMessageError(ValueError):
    """An idempotency key was reused for different message content."""


class MessageInProgressError(DuplicateMessageError):
    """An idempotent request is already being processed."""


@dataclass(frozen=True, slots=True)
class ConversationHistoryMessage:
    id: UUID
    sequence: int
    role: str
    content: str
    language: str | None


@dataclass(frozen=True, slots=True)
class UserMessageReceipt:
    message_id: UUID
    inserted: bool
    history: tuple[ConversationHistoryMessage, ...] = ()
    effective_language: str = "auto"
    response_snapshot: dict[str, Any] | None = None
    processing_started_at: datetime | None = None
    replayed: bool = False


_PROCESSING_LEASE = timedelta(minutes=10)


class ConversationService:
    """Persist only user input and final user-facing assistant responses."""

    def __init__(
        self,
        database: DatabaseRuntime,
        *,
        retention: timedelta = timedelta(days=30),
        max_history_messages: int = 12,
    ) -> None:
        if retention <= timedelta(0):
            raise ValueError("retention must be positive")
        if (
            isinstance(max_history_messages, bool)
            or not isinstance(max_history_messages, int)
            or max_history_messages < 1
        ):
            raise ValueError("max_history_messages must be a positive integer")
        self._database = database
        self._retention = retention
        self._max_history_messages = max_history_messages

    def create_conversation(self, *, language_preference: str | None = None) -> UUID:
        now = datetime.now(timezone.utc)
        conversation_id = uuid4()
        with self._database.transaction() as session:
            session.add(
                Conversation(
                    id=conversation_id,
                    created_at=now,
                    updated_at=now,
                    expires_at=now + self._retention,
                    language_preference=language_preference,
                )
            )
        return conversation_id

    def get_conversation(self, conversation_id: UUID) -> Conversation:
        with self._database.session() as session:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None or _is_expired(conversation.expires_at):
                raise ConversationUnavailableError
            return conversation

    def load_recent_history(
        self,
        conversation_id: UUID,
        *,
        limit: int | None = None,
    ) -> tuple[ConversationHistoryMessage, ...]:
        bounded_limit = self._max_history_messages if limit is None else min(
            limit, self._max_history_messages
        )
        if bounded_limit < 1:
            raise ValueError("limit must be positive")
        with self._database.session() as session:
            _require_active_conversation(session, conversation_id)
            rows = session.scalars(
                select(ConversationMessage)
                .where(ConversationMessage.conversation_id == conversation_id)
                .order_by(ConversationMessage.sequence.desc())
                .limit(bounded_limit)
            ).all()
            return tuple(
                ConversationHistoryMessage(
                    id=row.id,
                    sequence=row.sequence,
                    role=row.role,
                    content=row.content,
                    language=row.language,
                )
                for row in reversed(rows)
            )

    def append_user_message(
        self,
        conversation_id: UUID,
        content: str,
        *,
        language: str | None = None,
        language_preference: str | None = None,
        clear_language_preference: bool = False,
        client_message_id: UUID | None = None,
    ) -> UserMessageReceipt:
        now = datetime.now(timezone.utc)
        try:
            with self._database.transaction() as session:
                conversation = _locked_active_conversation(session, conversation_id)
                if client_message_id is not None:
                    prior = session.scalar(
                        select(ConversationMessage).where(
                            ConversationMessage.conversation_id == conversation_id,
                            ConversationMessage.client_message_id == client_message_id,
                        )
                    )
                    if prior is not None:
                        if prior.role != "user" or prior.content != content:
                            raise DuplicateMessageError
                        return UserMessageReceipt(prior.id, inserted=False)

                sequence = conversation.next_sequence
                conversation.next_sequence += 1
                conversation.version += 1
                conversation.updated_at = now
                conversation.expires_at = now + self._retention
                if language_preference is not None:
                    conversation.language_preference = language_preference
                elif clear_language_preference:
                    conversation.language_preference = None
                message = ConversationMessage(
                    conversation_id=conversation_id,
                    sequence=sequence,
                    role="user",
                    content=content,
                    language=language,
                    client_message_id=client_message_id,
                    created_at=now,
                )
                session.add(message)
                session.flush()
                return UserMessageReceipt(message.id, inserted=True)
        except IntegrityError as exc:
            if client_message_id is not None:
                raise DuplicateMessageError from exc
            raise

    def begin_turn(
        self,
        conversation_id: UUID,
        content: str,
        *,
        requested_language: str,
        language_was_requested: bool,
        client_message_id: UUID | None = None,
    ) -> UserMessageReceipt:
        """Atomically claim a turn, snapshot its history, and append its user input."""
        now = datetime.now(timezone.utc)
        with self._database.transaction() as session:
            conversation = _locked_active_conversation(session, conversation_id)
            prior: ConversationMessage | None = None
            if client_message_id is not None:
                prior = session.scalar(
                    select(ConversationMessage).where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.client_message_id == client_message_id,
                    )
                )
                if prior is not None:
                    if prior.role != "user" or prior.content != content:
                        raise DuplicateMessageError
                    if (
                        language_was_requested
                        and prior.language is not None
                        and requested_language != prior.language
                    ):
                        raise DuplicateMessageError
                    if prior.response_snapshot is not None:
                        return UserMessageReceipt(
                            message_id=prior.id,
                            inserted=False,
                            response_snapshot=prior.response_snapshot,
                            replayed=True,
                        )
                    existing_response = session.scalar(
                        select(ConversationMessage.id).where(
                            ConversationMessage.reply_to_message_id == prior.id
                        )
                    )
                    if existing_response is not None:
                        raise DuplicateMessageError
                    if prior.processing_started_at is not None:
                        started_at = _as_utc(prior.processing_started_at)
                        if now - started_at < _PROCESSING_LEASE:
                            raise MessageInProgressError
                    processing_started_at = now
                    prior.processing_started_at = processing_started_at
                    conversation.version += 1
                    conversation.updated_at = now
                    conversation.expires_at = now + self._retention
                    history = _load_history_before(
                        session,
                        conversation_id,
                        prior.sequence,
                        self._max_history_messages,
                    )
                    effective_language = prior.language or requested_language
                    session.flush()
                    return UserMessageReceipt(
                        message_id=prior.id,
                        inserted=False,
                        history=history,
                        effective_language=effective_language,
                        processing_started_at=processing_started_at,
                    )

            if language_was_requested:
                effective_language = requested_language
                conversation.language_preference = (
                    None if requested_language == "auto" else requested_language
                )
            else:
                effective_language = (
                    conversation.language_preference or requested_language
                )

            sequence = conversation.next_sequence
            conversation.next_sequence += 1
            conversation.version += 1
            conversation.updated_at = now
            conversation.expires_at = now + self._retention
            processing_started_at = now if client_message_id is not None else None
            message = ConversationMessage(
                conversation_id=conversation_id,
                sequence=sequence,
                role="user",
                content=content,
                language=effective_language,
                client_message_id=client_message_id,
                processing_started_at=processing_started_at,
                created_at=now,
            )
            session.add(message)
            history = _load_history_before(
                session,
                conversation_id,
                sequence,
                self._max_history_messages,
            )
            session.flush()
            return UserMessageReceipt(
                message_id=message.id,
                inserted=True,
                history=history,
                effective_language=effective_language,
                processing_started_at=processing_started_at,
            )

    def append_final_response(
        self,
        conversation_id: UUID,
        user_message_id: UUID,
        content: str,
        *,
        language: str | None = None,
        response_snapshot: dict[str, Any] | None = None,
        processing_started_at: datetime | None = None,
    ) -> UUID:
        now = datetime.now(timezone.utc)
        with self._database.transaction() as session:
            conversation = _locked_active_conversation(session, conversation_id)
            user_message = session.scalar(
                select(ConversationMessage).where(
                    ConversationMessage.id == user_message_id,
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.role == "user",
                )
            )
            if user_message is None:
                raise ConversationUnavailableError
            if user_message.processing_started_at is not None and (
                processing_started_at is None
                or _as_utc(user_message.processing_started_at)
                != _as_utc(processing_started_at)
            ):
                raise MessageInProgressError
            if (
                processing_started_at is not None
                and user_message.processing_started_at is None
            ):
                raise MessageInProgressError

            existing = session.scalar(
                select(ConversationMessage).where(
                    ConversationMessage.reply_to_message_id == user_message_id
                )
            )
            conversation.version += 1
            conversation.updated_at = now
            conversation.expires_at = now + self._retention
            if existing is not None:
                if existing.content != content:
                    raise DuplicateMessageError
                if (
                    response_snapshot is not None
                    and user_message.response_snapshot is not None
                    and user_message.response_snapshot != response_snapshot
                ):
                    raise DuplicateMessageError
                if response_snapshot is not None:
                    user_message.response_snapshot = response_snapshot
                user_message.processing_started_at = None
                return existing.id

            sequence = conversation.next_sequence
            conversation.next_sequence += 1
            message = ConversationMessage(
                conversation_id=conversation_id,
                sequence=sequence,
                role="assistant",
                content=content,
                language=language,
                reply_to_message_id=user_message_id,
                created_at=now,
            )
            session.add(message)
            if response_snapshot is not None:
                user_message.response_snapshot = response_snapshot
            user_message.processing_started_at = None
            session.flush()
            return message.id

    def mark_turn_failed(
        self,
        conversation_id: UUID,
        user_message_id: UUID,
        *,
        processing_started_at: datetime | None,
    ) -> None:
        """Release a failed request claim only if it still owns the lease."""
        if processing_started_at is None:
            return
        with self._database.transaction() as session:
            conversation = _locked_active_conversation(session, conversation_id)
            user_message = session.scalar(
                select(ConversationMessage).where(
                    ConversationMessage.id == user_message_id,
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.role == "user",
                )
            )
            if user_message is None:
                raise ConversationUnavailableError
            if (
                user_message.response_snapshot is None
                and user_message.processing_started_at is not None
                and _as_utc(user_message.processing_started_at)
                == _as_utc(processing_started_at)
            ):
                user_message.processing_started_at = None
                conversation.version += 1

    def cleanup_expired(self, *, batch_size: int = 500) -> int:
        """Explicitly delete at most ``batch_size`` expired conversations."""
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        now = datetime.now(timezone.utc)
        with self._database.transaction() as session:
            expired_ids = session.scalars(
                select(Conversation.id)
                .where(Conversation.expires_at <= now)
                .order_by(Conversation.expires_at)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            ).all()
            if expired_ids:
                session.query(Conversation).filter(
                    Conversation.id.in_(expired_ids)
                ).delete(synchronize_session=False)
            return len(expired_ids)


def _is_expired(expires_at: datetime) -> bool:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def _require_active_conversation(session, conversation_id: UUID) -> Conversation:
    conversation = session.get(Conversation, conversation_id)
    if conversation is None or _is_expired(conversation.expires_at):
        raise ConversationUnavailableError
    return conversation


def _load_history_before(
    session,
    conversation_id: UUID,
    sequence: int,
    limit: int,
) -> tuple[ConversationHistoryMessage, ...]:
    rows = session.scalars(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.sequence < sequence,
        )
        .order_by(ConversationMessage.sequence.desc())
        .limit(limit)
    ).all()
    return tuple(
        ConversationHistoryMessage(
            id=row.id,
            sequence=row.sequence,
            role=row.role,
            content=row.content,
            language=row.language,
        )
        for row in reversed(rows)
    )


def _as_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def _locked_active_conversation(session, conversation_id: UUID) -> Conversation:
    conversation = session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .with_for_update()
    )
    if conversation is None or _is_expired(conversation.expires_at):
        raise ConversationUnavailableError
    return conversation


__all__ = [
    "ConversationHistoryMessage",
    "ConversationService",
    "ConversationUnavailableError",
    "DuplicateMessageError",
    "MessageInProgressError",
    "UserMessageReceipt",
]
