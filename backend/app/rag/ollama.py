"""Ollama providers: embeddings (RAG_DESIGN.md §3) and answer generation (§11).

Shared by both (`OllamaClient`):
- Ollama is a local service configured by the operator, so it does not go through the
  public-web fetcher. Instead, a non-loopback URL is refused before any connection
  unless `KORPUS_OLLAMA_ALLOW_REMOTE` is set: case text would leave the machine.
- No proxy (`trust_env=False`), no redirects, bounded response size. Input text and
  model output are never logged.
- Calls of one provider are serialized across threads: Ollama would not answer a second
  concurrent request sooner, and both would compete for the same GPU/CPU.

Embeddings: `POST /api/embed` with `truncate: false` and one input per request (Ollama
otherwise silently truncates long input; one request per chunk gives its exact token
count). Every response is checked: one vector, the configured dimension, finite numbers,
a positive token count.

Generation: `POST /api/chat`, streamed so the UI can show progress, with `num_ctx`
always set (Ollama's default context is far below the model's and drops the start of a
longer prompt silently). The caller checks the reported prompt size against it.
"""

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx2

from app.core.config import Settings
from app.rag.embeddings import Embedding, ModelError, ModelInfo, check_vector

logger = logging.getLogger("korpus.ollama")

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
# Ollama's answer for an unknown model: `model 'x' not found`.
_MODEL_NOT_FOUND = re.compile(r"^model .+ not found")
# Model lookups do not load the model, so they should answer quickly.
LOOKUP_TIMEOUT_S = 10.0
_CONNECT_TIMEOUT_S = 5.0


def installed_name(model: str) -> str:
    """Ollama's name for a model given without a tag: `bge-m3` -> `bge-m3:latest`."""
    return model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"


class OllamaClient:
    """HTTP access to one Ollama model, with the safety rules above."""

    _not_supported = ("ollama_rejected", "The model cannot do this.")
    _invalid = "ollama_rejected"  # code for an unusable response

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        allow_remote: bool,
        is_local: bool,
        timeout_s: float,
        transport: httpx2.BaseTransport | None = None,  # tests inject httpx2.MockTransport
    ) -> None:
        self._base_url = base_url
        self._model = model
        self._allowed = is_local or allow_remote
        self._timeout_s = timeout_s
        self._transport = transport
        self._lock = threading.Lock()
        if not is_local and allow_remote:
            logger.warning("a non-loopback Ollama is used; case text leaves this machine")

    @property
    def model(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    def describe(self) -> ModelInfo:
        """The installed model, from `/api/tags` and `/api/show`, without loading it."""
        wanted = installed_name(self._model)
        tags = self._request("GET", "/api/tags", None, LOOKUP_TIMEOUT_S)
        models = tags.get("models") if isinstance(tags, dict) else None
        if not isinstance(models, list):
            raise ModelError("ollama_rejected", "Ollama's model list has an unknown format.")
        entry = next((m for m in models if isinstance(m, dict) and m.get("name") == wanted), None)
        if entry is None:
            raise self._model_missing()
        digest = entry.get("digest")
        if not isinstance(digest, str) or not digest:
            raise ModelError("ollama_rejected", "Ollama did not report the model digest.")

        show = self._request("POST", "/api/show", {"model": wanted}, LOOKUP_TIMEOUT_S)
        info = show.get("model_info") if isinstance(show, dict) else None
        info = info if isinstance(info, dict) else {}
        architecture = info.get("general.architecture")
        capabilities = show.get("capabilities") if isinstance(show, dict) else None
        listed = tuple(str(c) for c in capabilities) if isinstance(capabilities, list) else None
        return ModelInfo(
            name=wanted,
            digest=digest,
            dimension=_positive_int(info.get(f"{architecture}.embedding_length")),
            context_length=_positive_int(info.get(f"{architecture}.context_length")),
            supports_embedding=("embedding" in listed) if listed is not None else None,
            capabilities=listed,
        )

    def _call(self, path: str, payload: Any, timeout_s: float) -> dict[str, Any]:
        """One serialized model call; the response must be a JSON object."""
        with self._lock:
            body = self._request("POST", path, payload, timeout_s)
        if not isinstance(body, dict):
            raise ModelError(self._invalid, "The response is not a JSON object.")
        return body

    def _model_missing(self) -> ModelError:
        return ModelError(
            "model_missing",
            f"Model {self._model!r} is not installed. Run: ollama pull {self._model}",
        )

    def _stream(
        self, path: str, payload: Any, timeout_s: float, on_object: Callable[[Any], None]
    ) -> None:
        """One serialized streaming call: each line of the response is a JSON value."""
        with self._lock:
            self._request("POST", path, payload, timeout_s, on_object=on_object)

    def _request(
        self,
        method: str,
        path: str,
        payload: Any,
        timeout_s: float,
        *,
        on_object: Callable[[Any], None] | None = None,
    ) -> Any:
        """The response as JSON, or with `on_object` each line of a streamed response is
        parsed and passed on as it arrives (`timeout_s` then also bounds the whole call)."""
        if not self._allowed:
            raise ModelError(
                "ollama_not_local",
                "KORPUS_OLLAMA_URL is not a loopback address. Case text would leave this "
                "machine; set KORPUS_OLLAMA_ALLOW_REMOTE=true only if that is intended.",
            )
        try:
            with (
                httpx2.Client(
                    base_url=self._base_url,
                    transport=self._transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=httpx2.Timeout(timeout_s, connect=min(_CONNECT_TIMEOUT_S, timeout_s)),
                ) as client,
                client.stream(method, path, json=payload) as response,
            ):
                status = response.status_code
                if status == 200 and on_object is not None:
                    _read_lines(response, self._invalid, on_object, timeout_s)
                    return None
                raw = _read_limited(response, self._invalid)
        except httpx2.TimeoutException as exc:
            detail = f"Ollama did not answer within {timeout_s:g} s."
            raise ModelError("ollama_unavailable", detail, transient=True) from exc
        except httpx2.HTTPError as exc:
            detail = f"Ollama is not reachable at {self._base_url} ({type(exc).__name__})."
            raise ModelError("ollama_unavailable", detail, transient=True) from exc

        if status == 200:
            try:
                return json.loads(raw)
            except ValueError as exc:
                raise ModelError(self._invalid, "Ollama's response is not JSON.") from exc
        message = _error_message(raw)
        if status == 404 and _MODEL_NOT_FOUND.match(message):
            raise self._model_missing()
        if status == 400 and "context length" in message:
            raise ModelError("input_too_long", message)
        if status == 501:
            raise ModelError(*self._not_supported)
        if status >= 500:
            raise ModelError(
                "ollama_unavailable", f"Ollama answered {status}: {message}", transient=True
            )
        raise ModelError("ollama_rejected", f"Ollama answered {status}: {message}")


class OllamaEmbeddingProvider(OllamaClient):
    def __init__(
        self,
        base_url: str,
        model: str,
        dimension: int,
        *,
        allow_remote: bool,
        is_local: bool,
        timeout_s: float = 180.0,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            base_url,
            model,
            allow_remote=allow_remote,
            is_local=is_local,
            timeout_s=timeout_s,
            transport=transport,
        )
        self._dimension = dimension
        self._not_supported = ("model_not_embedding", f"Model {model!r} cannot produce embeddings.")
        self._invalid = "embedding_invalid"
        self.last_verified_dimension: int | None = None

    @classmethod
    def from_settings(
        cls, settings: Settings, transport: httpx2.BaseTransport | None = None
    ) -> "OllamaEmbeddingProvider":
        return cls(
            settings.ollama_url,
            settings.embedding_model,
            settings.embedding_dimension,
            allow_remote=settings.ollama_allow_remote,
            is_local=settings.ollama_is_local,
            timeout_s=settings.ollama_timeout_s,
            transport=transport,
        )

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, text: str) -> Embedding:
        if not text.strip():
            raise ValueError("Refusing to embed empty text.")
        body = self._call(
            "/api/embed", {"model": self._model, "input": text, "truncate": False}, self._timeout_s
        )
        vectors = body.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != 1:
            raise ModelError("embedding_invalid", "Expected exactly one embedding.")
        vector = check_vector(vectors[0], self._dimension)
        token_count = _positive_int(body.get("prompt_eval_count"))
        if token_count is None:
            raise ModelError("embedding_invalid", "The response has no token count.")
        self.last_verified_dimension = len(vector)
        return Embedding(vector=vector, token_count=token_count)


@dataclass(frozen=True)
class Generation:
    text: str
    # As the model counted them; compared against num_ctx by the caller. None when a
    # cloud provider does not report it (it refuses an over-long prompt instead).
    prompt_tokens: int | None
    output_tokens: int
    truncated: bool  # stopped at num_predict, not at the end of the answer
    reasoning: str = ""  # a reasoning model's thinking, when the provider returns it


class OllamaGenerationProvider(OllamaClient):
    name = "ollama"
    label = "Ollama"
    local = True  # runs on this machine's GPU: indexing pauses while it generates

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        allow_remote: bool,
        is_local: bool,
        num_ctx: int = 8192,
        num_predict: int = 700,
        timeout_s: float = 600.0,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            base_url,
            model,
            allow_remote=allow_remote,
            is_local=is_local,
            timeout_s=timeout_s,
            transport=transport,
        )
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self._not_supported = ("model_not_generative", f"Model {model!r} cannot generate text.")
        self._invalid = "generation_invalid"

    @classmethod
    def from_settings(
        cls, settings: Settings, transport: httpx2.BaseTransport | None = None
    ) -> "OllamaGenerationProvider":
        return cls(
            settings.ollama_url,
            settings.llm_model,
            allow_remote=settings.ollama_allow_remote,
            is_local=settings.ollama_is_local,
            num_ctx=settings.llm_num_ctx,
            num_predict=settings.llm_num_predict,
            timeout_s=settings.llm_timeout_s,
            transport=transport,
        )

    def generate(
        self,
        system: str,
        user: str,
        *,
        num_predict: int,
        temperature: float = 0.1,
        on_text: Callable[[str, int], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,  # Gemma 3 does not reason
    ) -> Generation:
        """The model's answer. It is streamed: `on_text` receives the text so far and the
        number of parts received (about one per token) as they arrive."""
        parts: list[str] = []
        last: dict[str, Any] = {}

        def take(value: Any) -> None:
            nonlocal last
            if not isinstance(value, dict):
                raise ModelError("generation_invalid", "The response is not a JSON object.")
            if value.get("error"):
                # An error after the stream started, e.g. the model runner stopped.
                detail = f"Ollama stopped: {str(value['error'])[:300]}"
                raise ModelError("ollama_unavailable", detail, transient=True)
            message = value.get("message")
            piece = message.get("content") if isinstance(message, dict) else None
            if isinstance(piece, str):
                parts.append(piece)
                if piece and on_text is not None:
                    on_text("".join(parts), len(parts))
            last = value

        self._stream(
            "/api/chat",
            {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "stream": True,
                "options": {
                    "num_ctx": self.num_ctx,
                    "num_predict": num_predict,
                    "temperature": temperature,
                },
            },
            self._timeout_s,
            take,
        )
        if not parts:
            raise ModelError("generation_invalid", "The response has no answer text.")
        text = "".join(parts)
        # The last object (`done: true`) carries the counts and why the model stopped.
        body = last
        prompt_tokens = _positive_int(body.get("prompt_eval_count"))
        if prompt_tokens is None:
            raise ModelError("generation_invalid", "The response has no prompt token count.")
        output_tokens = body.get("eval_count")
        return Generation(
            text=text,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens if isinstance(output_tokens, int) else 0,
            truncated=body.get("done_reason") == "length",
        )


def _read_lines(
    response: httpx2.Response,
    invalid_code: str,
    on_object: Callable[[Any], None],
    timeout_s: float,
) -> None:
    """Newline-delimited JSON, with the same size limit as a whole response and a deadline
    for the whole stream (the client's read timeout only bounds the wait for each part)."""
    deadline = time.monotonic() + timeout_s
    size = 0
    for line in response.iter_lines():
        size += len(line)
        if size > MAX_RESPONSE_BYTES:
            raise ModelError(invalid_code, "Ollama's response is unexpectedly large.")
        if time.monotonic() > deadline:
            detail = f"Ollama did not finish within {timeout_s:g} s."
            raise ModelError("ollama_unavailable", detail, transient=True)
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError as exc:
            raise ModelError(invalid_code, "Ollama's response is not JSON.") from exc
        on_object(value)


def _read_limited(response: httpx2.Response, invalid_code: str) -> bytes:
    data = bytearray()
    for part in response.iter_bytes():
        data += part
        if len(data) > MAX_RESPONSE_BYTES:
            raise ModelError(invalid_code, "Ollama's response is unexpectedly large.")
    return bytes(data)


def _error_message(raw: bytes) -> str:
    """Ollama's `{"error": "..."}` text, shortened. It describes the request, not the input."""
    try:
        body = json.loads(raw)
    except ValueError:
        return raw[:200].decode("utf-8", "replace")
    error = body.get("error") if isinstance(body, dict) else None
    return str(error)[:300] if error else ""


def _positive_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None
