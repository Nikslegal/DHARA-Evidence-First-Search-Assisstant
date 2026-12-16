"""Conservative follow-up query expansion using only prior user questions."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.services.conversation import ConversationHistoryMessage


_REFERENCE_RE = re.compile(
    r"\b(?:it|its|they|them|their|there|such|same)\b"
    r"|\b(?:this|that|these|those)(?=\s*(?:[?.!,;:]|$))",
    re.IGNORECASE,
)
_ELLIPTICAL_START_RE = re.compile(
    r"^\s*(?:and\b|also\b|what about\b|how about\b|then\b)",
    re.IGNORECASE,
)
_MAX_CONTEXT_QUESTIONS = 3


@dataclass(frozen=True, slots=True)
class ContextualizedQuery:
    query: str
    needs_clarification: bool = False


def contextualize_query(
    query: str,
    history: Sequence[ConversationHistoryMessage],
) -> ContextualizedQuery:
    """Expand reference-dependent follow-ups without using assistant claims.

    Earlier assistant messages are deliberately ignored: they are never facts or
    evidence. The returned context consists only of prior user questions.
    """
    if not _REFERENCE_RE.search(query) and not _ELLIPTICAL_START_RE.search(query):
        return ContextualizedQuery(query=query)

    prior_user_questions = [
        message.content.strip()
        for message in history
        if message.role == "user" and message.content.strip()
    ]
    subject_questions = {
        " ".join(question.casefold().split())
        for question in prior_user_questions
        if not _REFERENCE_RE.search(question)
        and not _ELLIPTICAL_START_RE.search(question)
    }
    if not subject_questions or len(subject_questions) > 1:
        return ContextualizedQuery(query=query, needs_clarification=True)

    prior_questions = prior_user_questions[-_MAX_CONTEXT_QUESTIONS:]
    if not prior_questions:
        return ContextualizedQuery(query=query, needs_clarification=True)

    context = "\n".join(f"- {question}" for question in prior_questions)
    return ContextualizedQuery(
        query=(
            f"Current follow-up question: {query}\n"
            f"Prior user questions for reference resolution only:\n{context}"
        )
    )


__all__ = ["ContextualizedQuery", "contextualize_query"]
