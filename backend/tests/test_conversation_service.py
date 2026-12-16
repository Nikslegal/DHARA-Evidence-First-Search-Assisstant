"""Persistence tests for bounded conversations using isolated SQLite storage."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.runtime import DatabaseRuntime
from app.database.session import create_session_factory, create_sqlite_engine, init_db
from app.models.conversations import Conversation, ConversationMessage
from app.services.conversation import (
    ConversationService,
    ConversationUnavailableError,
    DuplicateMessageError,
    MessageInProgressError,
)


@pytest.fixture
def database(tmp_path):
    engine = create_sqlite_engine(tmp_path / "conversations.sqlite3")
    init_db(engine)
    runtime = DatabaseRuntime(engine, create_session_factory(engine))
    yield runtime
    engine.dispose()


def test_conversation_model_server_defaults_match_migration_0004() -> None:
    for column_name in ("version", "next_sequence"):
        column = Conversation.__table__.c[column_name]
        assert column.default is not None
        assert column.default.arg == 1
        assert column.server_default is not None
        assert column.server_default.arg == "1"


def test_messages_are_ordered_and_history_is_bounded(database) -> None:
    service = ConversationService(database, max_history_messages=3)
    conversation_id = service.create_conversation(language_preference="hindi")

    first = service.append_user_message(conversation_id, "First question")
    service.append_final_response(conversation_id, first.message_id, "First answer")
    second = service.append_user_message(conversation_id, "Second question")
    service.append_final_response(conversation_id, second.message_id, "Second answer")

    history = service.load_recent_history(conversation_id)
    assert [message.content for message in history] == [
        "First answer",
        "Second question",
        "Second answer",
    ]
    assert [message.sequence for message in history] == [2, 3, 4]
    assert service.get_conversation(conversation_id).language_preference == "hindi"


def test_duplicate_client_message_id_does_not_store_user_twice(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    request_id = uuid4()

    first = service.append_user_message(
        conversation_id, "Same input", client_message_id=request_id
    )
    retry = service.append_user_message(
        conversation_id, "Same input", client_message_id=request_id
    )
    history = service.load_recent_history(conversation_id)

    assert first.inserted
    assert not retry.inserted
    assert retry.message_id == first.message_id
    assert len(history) == 1
    assert history[0].content == "Same input"


def test_reused_client_message_id_with_different_content_is_rejected(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    request_id = uuid4()
    service.append_user_message(
        conversation_id, "Original content", client_message_id=request_id
    )

    with pytest.raises(DuplicateMessageError):
        service.append_user_message(
            conversation_id, "Different content", client_message_id=request_id
        )


def test_completed_response_is_not_overwritten(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    user = service.append_user_message(conversation_id, "Question")

    response_id = service.append_final_response(
        conversation_id, user.message_id, "Verified first response"
    )
    with pytest.raises(DuplicateMessageError):
        service.append_final_response(
            conversation_id, user.message_id, "Freshly generated duplicate"
        )

    assert response_id
    assert [message.content for message in service.load_recent_history(conversation_id)] == [
        "Question",
        "Verified first response",
    ]


def test_begin_turn_atomically_returns_bounded_history_before_current_message(
    database,
) -> None:
    service = ConversationService(database, max_history_messages=3)
    conversation_id = service.create_conversation()
    first = service.append_user_message(conversation_id, "Savings account details")
    service.append_final_response(conversation_id, first.message_id, "Verified answer")

    turn = service.begin_turn(
        conversation_id,
        "What is its minimum balance?",
        requested_language="auto",
        language_was_requested=False,
    )

    assert [message.content for message in turn.history] == [
        "Savings account details",
        "Verified answer",
    ]
    assert turn.effective_language == "auto"
    assert turn.inserted
    assert [message.content for message in service.load_recent_history(conversation_id)] == [
        "Savings account details",
        "Verified answer",
        "What is its minimum balance?",
    ]


def test_idempotent_turn_replays_snapshot_and_rejects_active_duplicate(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    request_id = uuid4()
    first = service.begin_turn(
        conversation_id,
        "Question",
        requested_language="english",
        language_was_requested=True,
        client_message_id=request_id,
    )

    with pytest.raises(MessageInProgressError):
        service.begin_turn(
            conversation_id,
            "Question",
            requested_language="english",
            language_was_requested=True,
            client_message_id=request_id,
        )

    snapshot = {
        "conversation_id": str(conversation_id),
        "verification": {"status": "verified"},
        "evidence": {"status": "prepared"},
    }
    service.append_final_response(
        conversation_id,
        first.message_id,
        "Verified response",
        response_snapshot=snapshot,
        processing_started_at=first.processing_started_at,
    )
    replay = service.begin_turn(
        conversation_id,
        "Question",
        requested_language="english",
        language_was_requested=True,
        client_message_id=request_id,
    )

    assert replay.replayed
    assert replay.response_snapshot == snapshot
    assert replay.message_id == first.message_id


def test_failed_idempotent_turn_can_be_reclaimed(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    request_id = uuid4()
    first = service.begin_turn(
        conversation_id,
        "Question",
        requested_language="auto",
        language_was_requested=False,
        client_message_id=request_id,
    )
    service.mark_turn_failed(
        conversation_id,
        first.message_id,
        processing_started_at=first.processing_started_at,
    )

    retry = service.begin_turn(
        conversation_id,
        "Question",
        requested_language="auto",
        language_was_requested=False,
        client_message_id=request_id,
    )

    assert not retry.inserted
    assert not retry.replayed
    assert retry.message_id == first.message_id
    assert retry.processing_started_at is not None
    assert retry.history == ()


def test_expired_processing_lease_can_be_reclaimed_and_fences_old_owner(
    database,
) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    request_id = uuid4()
    first = service.begin_turn(
        conversation_id,
        "Question",
        requested_language="auto",
        language_was_requested=False,
        client_message_id=request_id,
    )
    with database.transaction() as session:
        message = session.get(ConversationMessage, first.message_id)
        assert message is not None
        message.processing_started_at = datetime.now(timezone.utc) - timedelta(
            minutes=11
        )

    retry = service.begin_turn(
        conversation_id,
        "Question",
        requested_language="auto",
        language_was_requested=False,
        client_message_id=request_id,
    )

    with pytest.raises(MessageInProgressError):
        service.append_final_response(
            conversation_id,
            first.message_id,
            "Stale response",
            response_snapshot={"status": "stale"},
            processing_started_at=first.processing_started_at,
        )
    assert retry.processing_started_at is not None
    assert retry.processing_started_at != first.processing_started_at


def test_conversations_are_isolated_and_expired_ids_are_unavailable(database) -> None:
    service = ConversationService(database)
    first_id = service.create_conversation()
    second_id = service.create_conversation()
    first_message = service.append_user_message(first_id, "Private first")
    service.append_final_response(first_id, first_message.message_id, "First answer")

    assert service.load_recent_history(second_id) == ()

    with database.transaction() as session:
        conversation = session.get(Conversation, first_id)
        assert conversation is not None
        conversation.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    with pytest.raises(ConversationUnavailableError):
        service.get_conversation(first_id)
    with pytest.raises(ConversationUnavailableError):
        service.load_recent_history(first_id)


def test_explicit_cleanup_cascades_messages(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    service.append_user_message(conversation_id, "Expired input")
    with database.transaction() as session:
        conversation = session.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    assert service.cleanup_expired(batch_size=1) == 1
    with database.session() as session:
        assert session.get(Conversation, conversation_id) is None
        assert session.scalars(select(ConversationMessage)).all() == []


def test_expired_conversation_cannot_accept_new_messages(database) -> None:
    service = ConversationService(database)
    conversation_id = service.create_conversation()
    with database.transaction() as session:
        conversation = session.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    with pytest.raises(ConversationUnavailableError):
        service.append_user_message(conversation_id, "Late message")
