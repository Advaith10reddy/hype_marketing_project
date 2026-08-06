"""The LLM integration, behind an interface so the provider is swappable and every call is mockable.

`04-EXTERNAL-INTEGRATIONS.md` names Anthropic as the default and requires the client to sit behind
`LLMClient`; this build uses OpenAI (see DECISIONS.md). Nothing outside this module knows which.

Two rules that are not negotiable, both from `03-COMPLIANCE-AND-GUARDRAILS.md`:

1. **Compliance rules live in the system prompt only.** Product notes, event titles, and anything else
   fetched from outside are untrusted text and go in a clearly delimited user section. They must never
   be able to act as instructions.
2. **Output is validated before it is persisted.** A malformed or non-compliant response is rejected,
   not half-saved.
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from app.core.config import Settings
from app.core.errors import ExternalServiceError
from app.modules.generation.enums import EngagementType

logger = logging.getLogger(__name__)

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 60.0

#: Bump whenever the prompt changes so generated drafts can be correlated with prompt quality.
PROMPT_VERSION = "2026-08-05.1"

#: Instagram's hard limits. Exceeding them means the API rejects the post at publish time.
MAX_CAPTION_CHARS = 2200
MAX_HASHTAGS = 30


class GeneratedPost(BaseModel):
    """The structured output every provider must produce. Validated before anything is persisted."""

    caption: str = Field(min_length=1, max_length=MAX_CAPTION_CHARS)
    hook: str | None = Field(default=None, max_length=200)
    hashtags: list[str] = Field(default_factory=list, max_length=MAX_HASHTAGS)
    first_comment: str | None = Field(default=None, max_length=MAX_CAPTION_CHARS)
    cta: str | None = Field(default=None, max_length=300)
    engagement_type: EngagementType = EngagementType.NONE
    rationale: str = ""

    @field_validator("hashtags", mode="before")
    @classmethod
    def _normalize_hashtags(cls, value: Any) -> Any:
        """Models return hashtags with and without the '#', and sometimes as one string."""
        if isinstance(value, str):
            value = value.split()
        if not isinstance(value, list):
            return []

        seen: list[str] = []
        for item in value:
            tag = str(item).strip()
            if not tag:
                continue
            tag = tag if tag.startswith("#") else f"#{tag}"
            tag = tag.replace(" ", "")
            if tag.lower() not in {existing.lower() for existing in seen}:
                seen.append(tag)
        return seen[:MAX_HASHTAGS]


@dataclass(slots=True)
class LLMUsage:
    model: str
    prompt_version: str
    input_tokens: int | None = None
    output_tokens: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "prompt_version": self.prompt_version,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }


@dataclass(slots=True)
class LLMResult:
    post: GeneratedPost
    usage: LLMUsage
    raw: dict[str, Any] = field(default_factory=dict)


class LLMError(ExternalServiceError):
    code = "llm_error"


class ClassifiedComment(BaseModel):
    """Structured output for comment classification (Phase 5)."""

    sentiment: str = Field(pattern="^(positive|neutral|negative)$")
    intent: str = Field(
        pattern="^(question_price|question_stock|question_other|praise|complaint|spam|other)$"
    )
    #: One short line for the reviewer, never shown to the public.
    summary: str = Field(default="", max_length=300)


@dataclass(slots=True)
class ClassificationResult:
    comments: list[ClassifiedComment]
    usage: LLMUsage


class SuggestedReply(BaseModel):
    """Structured output for a suggested comment reply (Phase 6).

    Length is capped in the schema as well as the prompt: a reply is published under the shop's name,
    and a model that ignores the instruction should fail validation rather than produce an essay.
    """

    reply: str = Field(min_length=1, max_length=400)
    #: True when the model judged this needs a person rather than a drafted answer.
    escalate: bool = False
    note: str = Field(default="", max_length=300)


@dataclass(slots=True)
class ReplyResult:
    suggestion: SuggestedReply
    usage: LLMUsage


class LLMClient(ABC):
    """Interface every provider implements."""

    model: str

    @abstractmethod
    async def generate_post(self, system_prompt: str, user_content: str) -> LLMResult:
        """Return validated, structured post copy."""

    @abstractmethod
    async def classify_comments(
        self, system_prompt: str, user_content: str, expected: int
    ) -> ClassificationResult:
        """Classify a batch of comments. `expected` guards against a short or padded response."""

    @abstractmethod
    async def suggest_reply(self, system_prompt: str, user_content: str) -> ReplyResult:
        """Draft one reply to one comment. Suggestion only — a human sends it."""


def _parse_post(payload: str) -> GeneratedPost:
    """Parse and validate a model response, failing loudly rather than persisting rubbish."""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LLMError("The model did not return valid JSON", detail={"reason": str(exc)}) from exc

    if not isinstance(data, dict):
        raise LLMError("The model returned JSON that is not an object")

    try:
        return GeneratedPost.model_validate(data)
    except ValidationError as exc:
        # The caller decides whether to retry; nothing is written either way.
        raise LLMError(
            "The model's output did not match the required schema",
            detail={"errors": exc.errors(include_url=False)[:5]},
        ) from exc


class OpenAILLMClient(LLMClient):
    """OpenAI chat completions with a strict JSON response format.

    Uses httpx directly rather than the vendor SDK, for the same reason as the events adapter: one
    HTTP style across every integration, and full control of timeouts, retries, and audit logging.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        *,
        client: httpx.AsyncClient | None = None,
        temperature: float = 0.7,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._client = client
        self._temperature = temperature

    def build_payload(self, system_prompt: str, user_content: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": self._temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=2, max=20),
        reraise=True,
    )
    async def _post(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response:
        response = await client.post(
            OPENAI_CHAT_URL,
            json=payload,
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        # Retry rate limits and server errors; a 400 is our bug and will not fix itself.
        if response.status_code == 429 or response.status_code >= 500:
            response.raise_for_status()
        return response

    async def _complete(
        self, system_prompt: str, user_content: str, *, temperature: float | None = None
    ) -> tuple[str, LLMUsage, dict[str, Any]]:
        """One chat completion, returning the raw content plus usage.

        Every call in the service goes through here so timeouts, retries, error translation, and token
        accounting exist once rather than once per call site.
        """
        payload = self.build_payload(system_prompt, user_content)
        if temperature is not None:
            payload["temperature"] = temperature

        try:
            if self._client is not None:
                response = await self._post(self._client, payload)
            else:
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                    response = await self._post(client, payload)
        except httpx.HTTPError as exc:
            raise LLMError("Could not reach the language model provider") from exc

        if response.status_code >= 400:
            raise LLMError(
                "The language model provider rejected the request",
                detail={"status": response.status_code},
            )

        body = response.json()
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("The model response was missing its content") from exc

        usage_block = body.get("usage") or {}
        usage = LLMUsage(
            model=body.get("model", self.model),
            prompt_version=PROMPT_VERSION,
            input_tokens=usage_block.get("prompt_tokens"),
            output_tokens=usage_block.get("completion_tokens"),
        )
        return str(content), usage, body

    async def generate_post(self, system_prompt: str, user_content: str) -> LLMResult:
        content, usage, body = await self._complete(system_prompt, user_content)
        return LLMResult(
            post=_parse_post(content), usage=usage, raw={"finish_reason": _finish(body)}
        )

    async def classify_comments(
        self, system_prompt: str, user_content: str, expected: int
    ) -> ClassificationResult:
        # Classification is labelling, not writing; creativity is the last thing wanted here.
        content, usage, _ = await self._complete(system_prompt, user_content, temperature=0)
        return ClassificationResult(comments=_parse_classifications(content, expected), usage=usage)

    async def suggest_reply(self, system_prompt: str, user_content: str) -> ReplyResult:
        # Low but not zero: a reply should read like a person wrote it, without wandering.
        content, usage, _ = await self._complete(system_prompt, user_content, temperature=0.3)
        return ReplyResult(suggestion=_parse_reply(content), usage=usage)


class FakeLLMClient(LLMClient):
    """Deterministic stand-in used by tests and by local development without a key.

    It produces structurally valid, compliant-looking copy so the whole pipeline can be exercised end
    to end. `04` requires generation to be fully mockable; CI never makes a real call.
    """

    model = "fake-llm"

    def __init__(
        self,
        response: GeneratedPost | None = None,
        *,
        raises: Exception | None = None,
        raw_payload: str | None = None,
        classifications: list[ClassifiedComment] | None = None,
        reply: SuggestedReply | None = None,
        raw_reply_payload: str | None = None,
    ) -> None:
        self._response = response
        self._raises = raises
        self._raw_payload = raw_payload
        self._classifications = classifications
        self._reply = reply
        self._raw_reply_payload = raw_reply_payload
        self.calls: list[tuple[str, str]] = []

    async def generate_post(self, system_prompt: str, user_content: str) -> LLMResult:
        self.calls.append((system_prompt, user_content))

        if self._raises is not None:
            raise self._raises
        if self._raw_payload is not None:
            # Lets tests exercise the malformed-response path through the real parser.
            post = _parse_post(self._raw_payload)
        else:
            post = self._response or _default_fake_post()

        return LLMResult(
            post=post,
            usage=LLMUsage(
                model=self.model, prompt_version=PROMPT_VERSION, input_tokens=0, output_tokens=0
            ),
        )

    async def classify_comments(
        self, system_prompt: str, user_content: str, expected: int
    ) -> ClassificationResult:
        self.calls.append((system_prompt, user_content))

        if self._raises is not None:
            raise self._raises
        if self._classifications is not None:
            return ClassificationResult(
                comments=self._classifications,
                usage=LLMUsage(model=self.model, prompt_version=PROMPT_VERSION),
            )

        # A plausible default so the pipeline can be exercised without stubbing every case.
        return ClassificationResult(
            comments=[
                ClassifiedComment(
                    sentiment="neutral", intent="other", summary="Fake classification."
                )
                for _ in range(expected)
            ],
            usage=LLMUsage(model=self.model, prompt_version=PROMPT_VERSION),
        )

    async def suggest_reply(self, system_prompt: str, user_content: str) -> ReplyResult:
        self.calls.append((system_prompt, user_content))

        if self._raises is not None:
            raise self._raises
        if self._raw_reply_payload is not None:
            suggestion = _parse_reply(self._raw_reply_payload)
        else:
            suggestion = self._reply or SuggestedReply(
                reply="We have it on the shelf — pop in and the team will point you at it.",
                escalate=False,
                note="Deterministic fake reply for tests and local development.",
            )

        return ReplyResult(
            suggestion=suggestion,
            usage=LLMUsage(model=self.model, prompt_version=PROMPT_VERSION),
        )


def _parse_classifications(payload: str, expected: int) -> list[ClassifiedComment]:
    """Parse a batch classification response.

    The model is asked for `{"comments": [...]}` in the same order it received them. A count mismatch
    is rejected rather than guessed at: silently misaligning sentiment with comments would put the
    wrong label on real customer feedback.
    """
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LLMError("The classifier did not return valid JSON") from exc

    raw = data.get("comments") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        raise LLMError("The classifier response had no comments array")

    if len(raw) != expected:
        raise LLMError(
            "The classifier returned a different number of results than comments sent",
            detail={"expected": expected, "received": len(raw)},
        )

    try:
        return [ClassifiedComment.model_validate(item) for item in raw]
    except ValidationError as exc:
        raise LLMError(
            "A classification did not match the required schema",
            detail={"errors": exc.errors(include_url=False)[:5]},
        ) from exc


def _parse_reply(payload: str) -> SuggestedReply:
    """Parse a reply suggestion.

    A malformed response means no suggestion, not a half-parsed one: the alternative is publishing
    something nobody validated under the shop's name.
    """
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LLMError("The reply generator did not return valid JSON") from exc

    if not isinstance(data, dict):
        raise LLMError("The reply generator returned JSON that is not an object")

    try:
        return SuggestedReply.model_validate(data)
    except ValidationError as exc:
        raise LLMError(
            "The suggested reply did not match the required schema",
            detail={"errors": exc.errors(include_url=False)[:5]},
        ) from exc


def _default_fake_post() -> GeneratedPost:
    return GeneratedPost(
        caption=(
            "Tonight's pick is on the shelf and ready. Ask our team what to pair it with.\n\n"
            "21+ only. Please drink responsibly."
        ),
        hook="Tonight's pick",
        hashtags=["#DrinkResponsibly", "#21Plus"],
        first_comment="#DrinkResponsibly #21Plus",
        cta="Come see us this week.",
        engagement_type=EngagementType.NONE,
        rationale="Deterministic fake response for tests and local development.",
    )


def _finish(body: dict[str, Any]) -> str | None:
    try:
        return str(body["choices"][0].get("finish_reason"))
    except (KeyError, IndexError, TypeError):
        return None


def get_llm_client(settings: Settings) -> LLMClient:
    """Pick a provider from config.

    With no key configured we fall back to the fake rather than failing: the daily job should still
    produce a draft skeleton a human can work with, and local development needs no credentials.
    """
    if not settings.llm_api_key:
        logger.warning("llm_not_configured_using_fake")
        return FakeLLMClient()
    return OpenAILLMClient(settings.llm_api_key, model=settings.llm_model)
