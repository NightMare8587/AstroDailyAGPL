"""Talking to the language model. ``GeminiClient`` uses the Gemini REST API; tests use a fake with the same shape."""
import base64
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("astrodaily.chat")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_STREAM_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"


class LlmError(Exception):
    """The model could not give an answer (network, quota, bad response). Never carries user text."""


@dataclass(frozen=True)
class Turn:
    role: str  # "user" or "assistant"
    text: str
    # Optional image bytes for the current user turn (never stored or logged). Only sent inline to Gemini.
    image: bytes | None = None
    image_mime: str | None = None


@dataclass(frozen=True)
class LlmResult:
    text: str
    tokens_in: int | None = None
    tokens_out: int | None = None
    model: str | None = None


class LlmClient(Protocol):
    def generate(self, system: str, turns: list[Turn], schema: dict | None = None) -> LlmResult: ...


class GeminiClient:
    def __init__(self, api_key: str, model: str, max_output_tokens: int = 600, timeout: int = 30, session=None,
                 temperature: float = 0.6):
        self.api_key, self.model = api_key, model
        self.max_output_tokens, self.timeout = max_output_tokens, timeout
        self.temperature = temperature
        if session is None:
            import requests
            session = requests.Session()
        self._session = session

    def _body(self, system: str, turns: list[Turn]) -> dict:
        def parts(t: Turn) -> list[dict]:
            out = [{"text": t.text}]
            if t.image is not None:
                out.append({"inlineData": {"mimeType": t.image_mime or "application/octet-stream",
                                           "data": base64.b64encode(t.image).decode("ascii")}})
            return out

        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user" if t.role == "user" else "model", "parts": parts(t)}
                         for t in turns],
            "generationConfig": {"maxOutputTokens": self.max_output_tokens, "temperature": self.temperature},
        }

    def stream(self, system: str, turns: list[Turn]) -> Iterator[str | LlmResult]:
        """Yields pieces of text as the model writes them, then one LlmResult with the whole text and token counts.
        Raises LlmError (before or during the answer) when the model cannot finish."""
        try:  # the key goes in a header, never in the URL, so it cannot end up in logs
            r = self._session.post(GEMINI_STREAM_URL.format(model=self.model), json=self._body(system, turns),
                                   timeout=self.timeout, headers={"x-goog-api-key": self.api_key}, stream=True)
        except Exception as exc:
            log.warning("gemini request failed: %s", type(exc).__name__)
            raise LlmError("network") from None
        if r.status_code != 200:
            log.warning("gemini returned status %s", r.status_code)
            raise LlmError(f"status {r.status_code}")
        whole, usage = [], {}
        try:
            # Bytes, decoded here as UTF-8: the server sends no charset, so letting requests decode would garble
            # Hindi and could split a line in the middle of a character.
            for raw in r.iter_lines():
                line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                if not line or not line.startswith("data:"):
                    continue
                data = json.loads(line[5:].strip())
                usage = data.get("usageMetadata") or usage
                for cand in data.get("candidates") or []:
                    piece = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [])
                    if piece:
                        whole.append(piece)
                        yield piece
        except LlmError:
            raise
        except Exception as exc:
            log.warning("gemini stream broke: %s", type(exc).__name__)
            raise LlmError("stream") from None
        text = "".join(whole).strip()
        if not text:
            raise LlmError("empty")
        yield LlmResult(text=text, tokens_in=usage.get("promptTokenCount"),
                        tokens_out=usage.get("candidatesTokenCount"), model=self.model)

    def generate(self, system: str, turns: list[Turn], schema: dict | None = None) -> LlmResult:
        """``schema`` (Gemini's responseSchema) makes the answer JSON of that shape."""
        body = self._body(system, turns)
        if schema is not None:
            body["generationConfig"].update(responseMimeType="application/json", responseSchema=schema)
        try:  # the key goes in a header, never in the URL, so it cannot end up in logs
            r = self._session.post(GEMINI_URL.format(model=self.model), json=body, timeout=self.timeout,
                                   headers={"x-goog-api-key": self.api_key})
        except Exception as exc:
            log.warning("gemini request failed: %s", type(exc).__name__)
            raise LlmError("network") from None
        if r.status_code != 200:
            log.warning("gemini returned status %s", r.status_code)
            raise LlmError(f"status {r.status_code}")
        try:
            data = r.json()
            cand = data["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"]).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            raise LlmError("blocked or empty") from None
        if not text:
            raise LlmError("empty")
        usage = data.get("usageMetadata") or {}
        return LlmResult(text=text, tokens_in=usage.get("promptTokenCount"),
                         tokens_out=usage.get("candidatesTokenCount"), model=self.model)
