"""Cloud answer generation through OpenAI-compatible APIs (ADR-0007), with a mocked HTTP
transport: no request leaves the machine in tests."""

import json

import httpx2
import pytest

from app.core.config import Settings
from app.rag.cloud import CLOUD_PROVIDERS, CloudGenerationProvider
from app.rag.embeddings import ModelError
from app.rag.providers import build_chain, clouds_without_key

KEY = "gsk_test_secret_key"


def sse(*events: object, done: bool = True) -> str:
    lines = [f"data: {json.dumps(e)}\n\n" for e in events]
    return "".join(lines) + ("data: [DONE]\n\n" if done else "")


def chunk(content: str | None = None, reasoning: str | None = None, **extra: object) -> dict:
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning"] = reasoning
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} | extra


def provider(
    handler,
    *,
    name: str = "groq",
    model: str = "openai/gpt-oss-120b",
    reasoning_effort: str | None = "low",
) -> CloudGenerationProvider:
    return CloudGenerationProvider(
        CLOUD_PROVIDERS[name],
        KEY,
        model,
        num_ctx=8000,
        num_predict=2048,
        reasoning_effort=reasoning_effort,
        transport=httpx2.MockTransport(handler),
    )


def replying(response: httpx2.Response, seen: list | None = None):
    def handle(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(request)
        return response

    return handle


def test_a_streamed_answer_with_reasoning_and_usage() -> None:
    body = sse(
        chunk(reasoning="The user asks who lost money. "),
        chunk(reasoning="S1 says Binance."),
        chunk(content="Binance "),
        chunk(content="[S1]."),
        {
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "x_groq": {"usage": {"prompt_tokens": 1500, "completion_tokens": 60}},
        },
    )
    seen: list[httpx2.Request] = []
    texts: list[tuple[str, int]] = []
    thoughts: list[str] = []

    result = provider(replying(httpx2.Response(200, text=body), seen)).generate(
        "system",
        "user",
        num_predict=2048,
        on_text=lambda t, n: texts.append((t, n)),
        on_reasoning=thoughts.append,
    )

    assert (result.text, result.prompt_tokens, result.output_tokens, result.truncated) == (
        "Binance [S1].",
        1500,
        60,
        False,
    )
    assert result.reasoning == "The user asks who lost money. S1 says Binance."
    assert texts == [("Binance ", 1), ("Binance [S1].", 2)]
    assert thoughts[-1] == result.reasoning
    [request] = seen
    assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    sent = json.loads(request.content)
    assert sent["stream"] is True and sent["max_tokens"] == 2048
    assert sent["temperature"] == 0.1 and sent["reasoning_effort"] == "low"
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]


def test_gemini_without_usage_or_reasoning_settings() -> None:
    body = sse(
        chunk(content="Jawaban [S1]."),
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]},
    )
    seen: list[httpx2.Request] = []
    result = provider(
        replying(httpx2.Response(200, text=body), seen),
        name="gemini",
        model="gemini-flash-lite-latest",
        reasoning_effort=None,
    ).generate("s", "u", num_predict=100)

    assert (result.prompt_tokens, result.output_tokens, result.truncated) == (None, 1, True)
    assert str(seen[0].url) == (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert "reasoning_effort" not in json.loads(seen[0].content)


@pytest.mark.parametrize(
    ("response", "code", "transient"),
    [
        (
            httpx2.Response(401, json={"error": {"message": f"Invalid API Key {KEY}"}}),
            "cloud_auth",
            False,
        ),
        (
            httpx2.Response(404, json={"error": {"message": "model not found"}}),
            "model_missing",
            False,
        ),
        (
            httpx2.Response(413, json={"error": {"message": "Request too large on TPM"}}),
            "input_too_long",
            False,
        ),
        (
            httpx2.Response(400, json={"error": {"message": "context length exceeded"}}),
            "input_too_long",
            False,
        ),
        (httpx2.Response(400, json=[{"error": {"message": "bad field"}}]), "cloud_rejected", False),
        (
            httpx2.Response(503, json={"error": {"message": "over capacity"}}),
            "cloud_unavailable",
            True,
        ),
        (httpx2.Response(200, text=sse(done=True)), "generation_invalid", False),
        (httpx2.Response(200, text="data: {not json}\n\n"), "generation_invalid", False),
        (
            httpx2.Response(200, text=sse({"error": {"message": "overloaded"}})),
            "cloud_unavailable",
            True,
        ),
    ],
)
def test_failures(response: httpx2.Response, code: str, transient: bool) -> None:
    with pytest.raises(ModelError) as info:
        provider(replying(response)).generate("s", "u", num_predict=10)
    assert (info.value.code, info.value.transient) == (code, transient)
    assert KEY not in info.value.detail and KEY not in str(info.value)


def test_a_rate_limit_says_when_to_ask_again() -> None:
    response = httpx2.Response(
        429,
        headers={"retry-after": "17"},
        json={"error": {"message": "Rate limit reached for tokens per minute"}},
    )
    with pytest.raises(ModelError) as info:
        provider(replying(response)).generate("s", "u", num_predict=10)
    assert (info.value.code, info.value.transient, info.value.retry_after_s) == (
        "rate_limited",
        True,
        17.0,
    )


def test_an_unreachable_provider_is_transient() -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route", request=request)

    with pytest.raises(ModelError) as info:
        provider(fail).generate("s", "u", num_predict=10)
    assert (info.value.code, info.value.transient) == ("cloud_unavailable", True)


def test_describe_checks_the_model_list_without_spending_tokens() -> None:
    models = httpx2.Response(
        200, json={"data": [{"id": "openai/gpt-oss-120b"}, {"id": "models/gemini-x"}]}
    )
    seen: list[httpx2.Request] = []
    assert provider(replying(models, seen)).describe().name == "openai/gpt-oss-120b"
    assert seen[0].method == "GET" and seen[0].url.path == "/openai/v1/models"
    assert provider(replying(models), name="gemini", model="gemini-x").describe()
    assert provider(replying(models), model="gemini-flash-lite-latest").describe()  # alias
    with pytest.raises(ModelError) as info:
        provider(replying(models), model="llama-gone").describe()
    assert info.value.code == "model_missing"
    with pytest.raises(ModelError) as info:
        provider(replying(httpx2.Response(401, json={}))).describe()
    assert info.value.code == "cloud_auth"


def make_settings(**kw: object) -> Settings:
    return Settings(_env_file=None, db_password="x", **kw)  # type: ignore[arg-type]


class Local:
    name = "ollama"
    label = "Ollama"
    local = True
    model = "gemma3:4b"
    num_ctx = 8192
    num_predict = 700


def test_the_chain_follows_the_configured_order_and_skips_keyless_clouds() -> None:
    local = Local()
    chain = build_chain(make_settings(gemini_api_key="g-key"), local)  # type: ignore[arg-type]
    assert [(p.name, p.local) for p in chain.providers] == [("gemini", False), ("ollama", True)]
    assert clouds_without_key(make_settings(gemini_api_key="g-key")) == ["groq"]

    both = build_chain(
        make_settings(groq_api_key="k1", gemini_api_key="k2", llm_providers="ollama, Gemini,groq"),
        local,  # type: ignore[arg-type]
    )
    assert [p.name for p in both.providers] == ["ollama", "gemini", "groq"]

    only_local = build_chain(make_settings(llm_providers="ollama", groq_api_key="k"), local)  # type: ignore[arg-type]
    assert [p.name for p in only_local.providers] == ["ollama"]

    no_keys = build_chain(make_settings(llm_providers="groq"), local)  # type: ignore[arg-type]
    assert [p.name for p in no_keys.providers] == ["ollama"]


@pytest.mark.parametrize("value", ["", "groq,groq", "openai", "groq,ollama,llama"])
def test_unknown_or_repeated_providers_are_refused(value: str) -> None:
    with pytest.raises(ValueError, match="llm_providers"):
        make_settings(llm_providers=value)
