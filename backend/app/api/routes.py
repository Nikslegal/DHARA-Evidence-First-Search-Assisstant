"""HTTP endpoints for health checks and evidence-first chat."""

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_chat_service, limit_chat_requests
from fastapi import Depends
from app.database.runtime import DatabaseUnavailableError
from app.generation import AnswerGenerationError
from app.retrieval.hybrid_engine import HybridRetrievalError
from app.schemas.answer import AnswerRequest
from app.schemas.api import (
    APIErrorResponse,
    ChatResponse,
    HealthResponse,
    RequestValidationErrorResponse,
)
from app.services.chat import ChatOrchestrationError, ChatService
from app.verification import VerificationError


router = APIRouter()

_CHAT_ERROR_RESPONSES = {
    422: {
        "model": RequestValidationErrorResponse,
        "description": "The request body failed schema or field validation.",
        "content": {
            "application/json": {
                "example": {
                    "detail": [
                        {
                            "loc": ["body", "query"],
                            "msg": "Field required",
                            "type": "missing",
                        }
                    ]
                }
            }
        },
    },
    502: {
        "model": APIErrorResponse,
        "description": "An orchestration contract failed; no unverified answer is returned.",
        "content": {
            "application/json": {
                "example": {"detail": "The answer could not be verified safely."}
            }
        },
    },
    503: {
        "model": APIErrorResponse,
        "description": "Retrieval, answer generation, or claim verification is unavailable.",
        "content": {
            "application/json": {
                "example": {
                    "detail": "Evidence-based answer generation is temporarily unavailable."
                }
            }
        },
    },
    500: {
        "model": APIErrorResponse,
        "description": "An unexpected server error occurred.",
        "content": {
            "application/json": {
                "example": {"detail": "The chat request could not be completed."}
            }
        },
    },
}


@router.get("/health", response_model=HealthResponse, tags=["health"])
async def health() -> HealthResponse:
    """Return process liveness without touching models or storage."""
    return HealthResponse()


@router.post(
    "/api/v1/chat",
    response_model=ChatResponse,
    responses=_CHAT_ERROR_RESPONSES,
    tags=["chat"],
)
async def chat(
    request: AnswerRequest,
    service: ChatService = Depends(get_chat_service),
    _limit=Depends(limit_chat_requests),
) -> ChatResponse:
    """Run the evidence-first pipeline and return only its verified result."""
    try:
        return await service.handle_chat(request)
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.public_detail,
        ) from None
    except HybridRetrievalError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Evidence retrieval is temporarily unavailable.",
        ) from exc
    except AnswerGenerationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Evidence-based answer generation is temporarily unavailable.",
        ) from exc
    except VerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Claim verification is temporarily unavailable.",
        ) from exc
    except ChatOrchestrationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The answer could not be verified safely.",
        ) from exc
    except Exception:
        # Do not include internal exception text, request data, or tracebacks in
        # the HTTP response. No logging is performed by this route.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The chat request could not be completed.",
        ) from None


__all__ = ["router"]
