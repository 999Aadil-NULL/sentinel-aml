"""LLM clients: Gemini (google-genai) for real runs, FakeLLM (canned JSON) for tests.

No keys in code or logs."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Protocol

from src.common import ROOT


@dataclass
class LLMResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0


class LLM(Protocol):
    name: str

    def complete(self, prompt: str, schema: Any | None = None) -> LLMResponse: ...


class QuotaExhausted(RuntimeError):
    """Raised on HTTP 429 and on every later call in the same session: no further LLM calls are made."""


@dataclass
class QuotaGuard:
    """Session-wide stop switch. Tripped by the first 429; once tripped, no client sharing it calls the API.

    One guard per session: per Streamlit browser session (st.session_state), per script run otherwise.
    """

    tripped: bool = False
    reason: str = ""

    def trip(self, reason: str) -> None:
        self.tripped, self.reason = True, reason[:200]


class FakeLLM:
    """Returns canned responses in order (the last one repeats). Records every prompt it receives."""

    def __init__(self, responses: list[str]):
        self.name = "fake"
        self.responses = list(responses)
        self.prompts: list[str] = []

    def complete(self, prompt: str, schema: Any | None = None) -> LLMResponse:
        self.prompts.append(prompt)
        i = min(len(self.prompts) - 1, len(self.responses) - 1)
        return LLMResponse(text=self.responses[i], input_tokens=len(prompt) // 4, output_tokens=50)


class GeminiLLM:
    """google-genai client; model id from .env (GEMINI_MODEL), temperature 0, JSON output."""

    MAX_RETRIES = 4
    BACKOFF_S = 3.0  # 3, 6, 12, 24 s (500/503 only; a 429 is never retried)

    def __init__(self, model: str | None = None, guard: QuotaGuard | None = None):
        from dotenv import load_dotenv
        from google import genai

        load_dotenv(ROOT / ".env")
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (put it in .env, which is gitignored)")
        self.name = model or os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        self._client = genai.Client(api_key=key)
        self.guard = guard if guard is not None else QuotaGuard()

    def _stopped(self) -> str:
        return f"LLM calls stopped for this session after a 429 ({self.guard.reason})"

    def complete(self, prompt: str, schema: Any | None = None) -> LLMResponse:
        if self.guard.tripped:  # quota guard: no API call once a 429 was seen in this session
            raise QuotaExhausted(self._stopped())
        from google.genai import types

        cfg = types.GenerateContentConfig(
            temperature=0,
            response_mime_type="application/json",
            response_schema=schema,
        )
        from google.genai import errors

        t0 = time.perf_counter()
        for i in range(self.MAX_RETRIES + 1):
            try:
                resp = self._client.models.generate_content(model=self.name, contents=prompt, config=cfg)
                break
            except errors.APIError as e:
                if e.code == 429:  # quota / rate limit: stop this session's LLM calls, do not retry
                    self.guard.trip(f"429 {e.status or ''} {e.message or ''}".strip())
                    raise QuotaExhausted(self._stopped()) from e
                if e.code not in (500, 503) or i == self.MAX_RETRIES:  # retry only transient overload
                    raise
                time.sleep(self.BACKOFF_S * 2**i)
        dt = time.perf_counter() - t0
        um = resp.usage_metadata
        return LLMResponse(
            text=resp.text or "",
            input_tokens=getattr(um, "prompt_token_count", 0) or 0,
            output_tokens=(getattr(um, "candidates_token_count", 0) or 0)
            + (getattr(um, "thoughts_token_count", 0) or 0),
            latency_s=dt,
        )
