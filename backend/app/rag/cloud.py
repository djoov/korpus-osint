"""Answer generation by cloud providers through OpenAI-compatible APIs (ADR-0007).

Groq and Google Gemini both offer `POST {base}/chat/completions` in the OpenAI format,
streamed as server-sent events, so one adapter serves both. Each provider's base URL is
fixed in code: the API key is sent there, so it is not configurable. The model and key
come from `.env`; a provider without a key is not used.

What leaves this machine: the system prompt, the question, and the excerpts given to the
model (RAG_DESIGN.md §11.1). Never documents, other chunks, or embeddings. The API key
is never logged and never put in an error message.

Failures map to codes the provider chain acts on (`providers.py`): `rate_limited`
(with `Retry-After`) and `cloud_unavailable` are transient; `cloud_auth`,
`model_missing`, `input_too_long`, `cloud_rejected`, and `generation_invalid` are not.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx2

from app.rag.embeddings import ModelError, ModelInfo
from app.rag.ollama import MAX_RESPONSE_BYTES, Generation

_CONNECT_TIMEOUT_S = 10.0
_LOOKUP_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class CloudSpec:
    name: str  # as in KORPUS_LLM_PROVIDERS
    label: str  # as shown to the user
    base_url: str


CLOUD_PROVIDERS = {
    "groq": CloudSpec("groq", "Groq", "https://api.groq.com/openai/v1"),
    "gemini": CloudSpec(
        "gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"
    ),
}


class CloudGenerationProvider:
    local = False

    def __init__(
        self,
        spec: CloudSpec,
        api_key: str,
        model: str,
        *,
        num_ctx: int,
        num_predict: int,
        reasoning_effort: str | None = None,
        timeout_s: float = 120.0,
        transport: httpx2.BaseTransport | None = None,  # tests inject httpx2.MockTransport
    ) -> None:
        self._spec = spec
        self._api_key = api_key
        self._model = model
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self._reasoning_effort = reasoning_effort or None
        self._timeout_s = timeout_s
        self._transport = transport

    @property
    def name(self) -> str:
        return self._spec.name

    @property
    def label(self) -> str:
        return self._spec.label

    @property
    def model(self) -> str:
        return self._model

    def describe(self) -> ModelInfo:
        """Whether the model is offered to this key (`GET /models`). Costs no tokens.
        `-latest` aliases are accepted even when the list does not name them."""
        body = self._get("/models")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise ModelError("cloud_rejected", f"{self.label}'s model list has an unknown format.")
        ids = {str(m.get("id")) for m in data if isinstance(m, dict)}
        listed = self._model in ids or f"models/{self._model}" in ids
        if not listed and not self._model.endswith("-latest"):
            raise ModelError(
                "model_missing", f"Model {self._model!r} is not offered by {self.label}."
            )
        return ModelInfo(self._model, "", None, None, False, ("completion",))

    def generate(
        self,
        system: str,
        user: str,
        *,
        num_predict: int,
        temperature: float = 0.1,
        on_text: Callable[[str, int], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> Generation:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": True,
            "temperature": temperature,
            "max_tokens": num_predict,
        }
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort

        parts: list[str] = []
        thinking: list[str] = []
        finish: str | None = None
        usage: dict[str, Any] = {}

        def take(event: Any) -> None:
            nonlocal finish, usage
            if not isinstance(event, dict):
                raise ModelError("generation_invalid", "A streamed event is not a JSON object.")
            if event.get("error"):
                raise ModelError(
                    "cloud_unavailable",
                    f"{self.label} stopped: {_message(event)}",
                    transient=True,
                )
            found = event.get("usage") or (event.get("x_groq") or {}).get("usage")
            if isinstance(found, dict):
                usage = found
            choices = event.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                return
            choice = choices[0]
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                return
            reasoning = delta.get("reasoning") or delta.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                thinking.append(reasoning)
                if on_reasoning is not None:
                    on_reasoning("".join(thinking))
            piece = delta.get("content")
            if isinstance(piece, str) and piece:
                parts.append(piece)
                if on_text is not None:
                    on_text("".join(parts), len(parts))

        self._stream(payload, take)
        if not parts:
            raise ModelError("generation_invalid", f"{self.label} returned no answer text.")
        prompt_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")
        return Generation(
            text="".join(parts),
            prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
            output_tokens=output_tokens if isinstance(output_tokens, int) else len(parts),
            truncated=finish == "length",
            reasoning="".join(thinking),
        )

    # --- HTTP -----------------------------------------------------------------------

    def _client(self, timeout_s: float) -> httpx2.Client:
        return httpx2.Client(
            base_url=self._spec.base_url,
            transport=self._transport,
            headers={"Authorization": f"Bearer {self._api_key}"},
            trust_env=False,
            follow_redirects=False,
            timeout=httpx2.Timeout(timeout_s, connect=min(_CONNECT_TIMEOUT_S, timeout_s)),
        )

    def _get(self, path: str) -> Any:
        try:
            with self._client(_LOOKUP_TIMEOUT_S) as client:
                response = client.get(path)
                raw = response.content[:MAX_RESPONSE_BYTES]
        except httpx2.HTTPError as exc:
            detail = f"{self.label} is not reachable ({type(exc).__name__})."
            raise ModelError("cloud_unavailable", detail, transient=True) from exc
        if response.status_code != 200:
            raise self._failure(response.status_code, raw, response)
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ModelError("cloud_rejected", f"{self.label}'s answer is not JSON.") from exc

    def _stream(self, payload: dict[str, Any], on_event: Callable[[Any], None]) -> None:
        deadline = time.monotonic() + self._timeout_s
        try:
            with (
                self._client(self._timeout_s) as client,
                client.stream("POST", "/chat/completions", json=payload) as response,
            ):
                if response.status_code != 200:
                    raise self._failure(response.status_code, _read(response), response)
                size = 0
                for line in response.iter_lines():
                    size += len(line)
                    if size > MAX_RESPONSE_BYTES:
                        raise ModelError("generation_invalid", "The response is too large.")
                    if time.monotonic() > deadline:
                        raise ModelError(
                            "cloud_unavailable",
                            f"{self.label} did not finish within {self._timeout_s:g} s.",
                            transient=True,
                        )
                    if not line.startswith("data:"):
                        continue  # blank separators, comments, `event:` lines
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                    except ValueError as exc:
                        raise ModelError("generation_invalid", "An event is not JSON.") from exc
                    on_event(event)
        except httpx2.TimeoutException as exc:
            detail = f"{self.label} did not answer within {self._timeout_s:g} s."
            raise ModelError("cloud_unavailable", detail, transient=True) from exc
        except httpx2.HTTPError as exc:
            detail = f"{self.label} is not reachable ({type(exc).__name__})."
            raise ModelError("cloud_unavailable", detail, transient=True) from exc

    def _failure(self, status: int, raw: bytes, response: httpx2.Response) -> ModelError:
        message = self._clean(_message_from(raw))
        if status in (401, 403):
            return ModelError(
                "cloud_auth",
                f"{self.label} refused the API key. Check KORPUS_{self.name.upper()}_API_KEY.",
            )
        if status == 404:
            return ModelError(
                "model_missing", f"Model {self._model!r} is not offered by {self.label}."
            )
        if status == 429:
            return ModelError(
                "rate_limited",
                f"{self.label}'s free quota is used up for now. {message}".strip(),
                transient=True,
                retry_after_s=_retry_after(response.headers.get("retry-after")),
            )
        # Groq answers 413 when the request is larger than the per-minute token quota.
        if status == 413 or (status == 400 and _too_long(message)):
            return ModelError("input_too_long", f"{self.label}: {message}")
        if status >= 500:
            return ModelError(
                "cloud_unavailable", f"{self.label} answered {status}: {message}", transient=True
            )
        return ModelError("cloud_rejected", f"{self.label} answered {status}: {message}")

    def _clean(self, text: str) -> str:
        """Provider messages never echo the key, but make sure."""
        return text.replace(self._api_key, "***") if self._api_key else text


def _read(response: httpx2.Response) -> bytes:
    data = bytearray()
    for part in response.iter_bytes():
        data += part
        if len(data) > MAX_RESPONSE_BYTES:
            break
    return bytes(data)


def _message(body: Any) -> str:
    """The provider's error text: OpenAI style `{"error": {"message": ...}}`, Gemini also
    wraps it in a list."""
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        error = error.get("message")
    return str(error)[:300] if error else ""


def _message_from(raw: bytes) -> str:
    try:
        return _message(json.loads(raw))
    except ValueError:
        return raw[:200].decode("utf-8", "replace")


def _too_long(message: str) -> bool:
    lowered = message.lower()
    return any(k in lowered for k in ("context length", "too long", "maximum context", "too large"))


def _retry_after(value: str | None) -> float | None:
    try:
        seconds = float(value) if value else None
    except ValueError:
        return None
    return seconds if seconds is not None and 0 <= seconds <= 86_400 else None
