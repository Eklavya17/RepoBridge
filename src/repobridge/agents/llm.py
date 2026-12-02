"""LLM access: a local Ollama client, plus recorded replies so tests run without a model.

    client = OllamaClient("gemma4:e4b")
    client = RecordingClient(client, "tests/cassettes/run.json")   # call once, save the reply
    client = ReplayClient("tests/cassettes/run.json")              # tests: no model needed

Only the standard library is used, so the core package needs no extra dependency.
"""

import concurrent.futures
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

MAX_OUTPUT_TOKENS = 4096


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMReply:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    seconds: float


class LLMClient(Protocol):
    model: str

    def complete(
        self, system: str, user: str, schema: dict[str, Any] | None = None
    ) -> LLMReply: ...


class OllamaClient:
    """Chat completion through a local Ollama server, temperature 0, JSON output."""

    def __init__(
        self, model: str, host: str | None = None, num_ctx: int = 16384, timeout: float = 600.0
    ) -> None:
        self.model = model
        self.host = (host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        self.num_ctx, self.timeout = num_ctx, timeout

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> LLMReply:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "format": schema or "json",
            "options": {
                "temperature": 0,
                "seed": 0,
                "num_ctx": self.num_ctx,
                # Without a cap a small model can generate until the client gives up, which
                # looks like a hang (2026-12-02). A cut reply fails JSON parsing, not the run.
                "num_predict": MAX_OUTPUT_TOKENS,
            },
        }
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=json.dumps(body).encode(),
            headers={"content-type": "application/json"},
        )
        start = time.perf_counter()

        def call() -> dict[str, Any]:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())

        # The socket timeout alone did not fire when the Ollama server hung with an open
        # connection (2026-12-01), so the whole call also gets a wall-clock limit. A hung
        # worker thread is abandoned; the run goes on with an llm_error.
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            data = pool.submit(call).result(timeout=self.timeout + min(30.0, self.timeout))
        except concurrent.futures.TimeoutError as exc:
            raise LLMError(
                f"no reply from Ollama within {self.timeout + min(30.0, self.timeout):.0f} s"
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"Ollama request to {self.host} failed: {exc}") from exc
        finally:
            pool.shutdown(wait=False)
        return LLMReply(
            text=data.get("message", {}).get("content", ""),
            model=self.model,
            prompt_tokens=int(data.get("prompt_eval_count", 0)),
            completion_tokens=int(data.get("eval_count", 0)),
            seconds=round(time.perf_counter() - start, 2),
        )


class OpenAIClient:
    """Chat completions on any OpenAI-compatible API (OpenAI GPT models, or a local vLLM /
    LM Studio server via ``base_url``). The API key is read from ``OPENAI_API_KEY``; it is never
    stored in run records or recorded replies."""

    def __init__(
        self,
        model: str,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float | None = 0.0,
        timeout: float = 600.0,
    ) -> None:
        self.model = model
        self.base_url = (
            base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
        ).rstrip("/")
        self._api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.temperature, self.timeout = temperature, timeout

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer {self._api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read())

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> LLMReply:
        if not self._api_key and "api.openai.com" in self.base_url:
            raise LLMError("OPENAI_API_KEY is not set")
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
        }
        if self.temperature is not None:
            body["temperature"] = self.temperature
        start = time.perf_counter()
        try:
            try:
                data = self._post(body)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")
                if exc.code == 400 and "temperature" in detail and "temperature" in body:
                    body.pop("temperature")  # some models only accept the default temperature
                    data = self._post(body)
                else:
                    raise LLMError(f"OpenAI API error {exc.code}: {detail[:300]}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"request to {self.base_url} failed: {exc}") from exc
        usage = data.get("usage") or {}
        choices = data.get("choices") or [{}]
        return LLMReply(
            text=(choices[0].get("message") or {}).get("content") or "",
            model=self.model,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            seconds=round(time.perf_counter() - start, 2),
        )


def make_client(spec: str, num_ctx: int = 8192) -> "LLMClient":
    """Build a client from ``provider:model``.

    ``ollama:qwen2.5:1.5b`` or a bare ``gemma4:e4b`` → local Ollama.
    ``openai:<model>`` → OpenAI-compatible API (set OPENAI_API_KEY; OPENAI_BASE_URL optional).
    """
    provider, _, model = spec.partition(":")
    if provider == "openai" and model:
        return OpenAIClient(model)
    if provider == "ollama" and model:
        return OllamaClient(model, num_ctx=num_ctx)
    return OllamaClient(spec, num_ctx=num_ctx)


def _key(model: str, system: str, user: str, schema: dict[str, Any] | None) -> str:
    blob = json.dumps([model, system, user, schema], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


class _Cassette:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.entries: dict[str, dict[str, Any]] = (
            json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        )

    def lookup(self, key: str) -> dict[str, Any] | None:
        if key not in self.entries and self.path.exists():  # another client may have saved
            self.entries.update(json.loads(self.path.read_text(encoding="utf-8")))
        return self.entries.get(key)

    def put(self, key: str, value: dict[str, Any]) -> None:
        """Merge with what is on disk, so several clients can share one file."""
        if self.path.exists():
            self.entries = {**json.loads(self.path.read_text(encoding="utf-8")), **self.entries}
        self.entries[key] = value
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.entries, indent=1, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )


class RecordingClient:
    """Wraps a real client: returns a stored reply if the same request was made before,
    otherwise calls the model and stores its reply."""

    def __init__(self, inner: LLMClient, cassette: str | Path) -> None:
        self.inner, self.model, self.cassette = inner, inner.model, _Cassette(cassette)

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> LLMReply:
        k = _key(self.model, system, user, schema)
        stored = self.cassette.lookup(k)
        if stored is not None:
            return LLMReply(**stored)
        reply = self.inner.complete(system, user, schema)
        self.cassette.put(k, asdict(reply))
        return reply


class ReplayClient:
    """Replays stored replies only; fails if a request was never recorded."""

    def __init__(self, cassette: str | Path, model: str | None = None) -> None:
        self.cassette = _Cassette(cassette)
        models = {e["model"] for e in self.cassette.entries.values()}
        self.model = model or (models.pop() if len(models) == 1 else "replay")

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> LLMReply:
        stored = self.cassette.lookup(_key(self.model, system, user, schema))
        if stored is None:
            raise LLMError(f"no recorded reply for this request in {self.cassette.path}")
        return LLMReply(**stored)
