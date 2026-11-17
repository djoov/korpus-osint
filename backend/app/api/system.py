"""System status for the indexing pipeline (RAG_DESIGN.md §6).

`GET /api/system/embedding` tells whether documents can be indexed: Ollama reachable,
model installed (with its digest), and the dimension the same in the configuration, the
model, and the database column. It looks the model up without loading it, so it answers
quickly even when the model is cold; the dimension of real responses is checked on every
embedding and reported once one has been made.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.db.session import get_session
from app.rag.embeddings import ModelError
from app.rag.models import embedding_column_dimension
from app.rag.ollama import OllamaEmbeddingProvider, OllamaGenerationProvider

router = APIRouter(prefix="/system", tags=["system"], responses=ERROR_RESPONSES)


class Problem(BaseModel):
    code: str
    message: str


class EmbeddingStatus(BaseModel):
    ready: bool
    ollama_url: str
    model: str
    installed_name: str | None
    model_digest: str | None
    configured_dimension: int
    model_dimension: int | None
    column_dimension: int | None
    last_verified_dimension: int | None
    problems: list[Problem]


@router.get("/embedding", response_model=EmbeddingStatus)
def embedding_status(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> EmbeddingStatus:
    provider: OllamaEmbeddingProvider = request.app.state.embedding_provider
    configured = provider.dimension
    problems: list[Problem] = []

    column = embedding_column_dimension(session)
    if column is None:
        problems.append(
            Problem(
                code="schema_missing",
                message="The embedding table does not exist. Run: uv run alembic upgrade head",
            )
        )
    elif column != configured:
        problems.append(
            Problem(
                code="dimension_mismatch",
                message=f"KORPUS_EMBEDDING_DIMENSION is {configured}, the database column "
                f"holds {column}. A different dimension needs a migration.",
            )
        )

    info = None
    try:
        info = provider.describe()
    except ModelError as error:
        problems.append(Problem(code=error.code, message=error.detail))
    if info is not None:
        if info.supports_embedding is False:
            problems.append(
                Problem(
                    code="model_not_embedding",
                    message=f"Model {info.name!r} cannot produce embeddings.",
                )
            )
        if info.dimension is not None and info.dimension != configured:
            problems.append(
                Problem(
                    code="dimension_mismatch",
                    message=f"Model {info.name!r} produces {info.dimension} dimensions; "
                    f"KORPUS_EMBEDDING_DIMENSION is {configured}.",
                )
            )

    return EmbeddingStatus(
        ready=not problems,
        ollama_url=provider.base_url,
        model=provider.model,
        installed_name=info.name if info else None,
        model_digest=info.digest if info else None,
        configured_dimension=configured,
        model_dimension=info.dimension if info else None,
        column_dimension=column,
        last_verified_dimension=provider.last_verified_dimension,
        problems=problems,
    )


class GenerationStatus(BaseModel):
    ready: bool
    model: str
    installed_name: str | None
    model_digest: str | None
    context_length: int | None
    num_ctx: int
    problems: list[Problem]


@router.get("/generation", response_model=GenerationStatus)
def generation_status(request: Request) -> GenerationStatus:
    """Whether questions can be answered: the answering model is installed and can
    generate text. Does not load the model."""
    provider: OllamaGenerationProvider = request.app.state.generation_provider
    problems: list[Problem] = []
    info = None
    try:
        info = provider.describe()
    except ModelError as error:
        problems.append(Problem(code=error.code, message=error.detail))
    if info is not None and info.capabilities is not None and "completion" not in info.capabilities:
        problems.append(
            Problem(
                code="model_not_generative",
                message=f"Model {info.name!r} cannot generate text. Set KORPUS_LLM_MODEL.",
            )
        )
    if info is not None and info.context_length and info.context_length < provider.num_ctx:
        problems.append(
            Problem(
                code="context_too_small",
                message=f"Model {info.name!r} supports {info.context_length} context tokens; "
                f"KORPUS_LLM_NUM_CTX is {provider.num_ctx}.",
            )
        )
    return GenerationStatus(
        ready=not problems,
        model=provider.model,
        installed_name=info.name if info else None,
        model_digest=info.digest if info else None,
        context_length=info.context_length if info else None,
        num_ctx=provider.num_ctx,
        problems=problems,
    )
