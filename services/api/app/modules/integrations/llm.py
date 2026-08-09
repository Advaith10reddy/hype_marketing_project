"""The LLM integration, behind an interface so the provider is swappable and every call is mockable.

The implementation currently uses Vertex AI Gemini in deployed environments and a deterministic fake
client for local development/tests. Nothing outside this module knows which provider is active.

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
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AIProvider, Settings
from app.core.errors import ExternalServiceError
from app.modules.generation.enums import EngagementType
from app.modules.integrations.audit import record_call
from app.modules.integrations.models import ExternalService

logger = logging.getLogger(__name__)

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


class VertexGeminiLLMClient(LLMClient):
    """Vertex AI Gemini over the public REST API.

    The google-genai SDK is the nicest direct development surface, but this app already uses httpx
    plus the shared outbound-call audit table. REST keeps those observability hooks in one style.
    """

    def __init__(
        self,
        *,
        project: str,
        location: str,
        model: str,
        temperature: float,
        service_account_json: str | None = None,
        session: AsyncSession | None = None,
        organization_id: uuid.UUID | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._project = project
        self._location = location
        self.model = model
        self._temperature = temperature
        self._service_account_json = service_account_json
        self._session = session
        self._organization_id = organization_id
        self._client = client

    @property
    def _endpoint(self) -> str:
        return (
            f"https://{self._location}-aiplatform.googleapis.com/v1/projects/{self._project}"
            f"/locations/{self._location}/publishers/google/models/{self.model}:generateContent"
        )

    def build_payload(
        self, system_prompt: str, user_content: str, *, temperature: float | None = None
    ) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_content}]}],
            "generationConfig": {
                "temperature": self._temperature if temperature is None else temperature,
                "responseMimeType": "application/json",
            },
        }

    async def _access_token(self) -> str:
        import anyio
        import google.auth
        from google.auth.transport.requests import Request

        service_account_json = self._service_account_json

        def _refresh() -> str:
            if service_account_json:
                from google.oauth2 import service_account

                credentials = service_account.Credentials.from_service_account_info(  # type: ignore[no-untyped-call]
                    json.loads(service_account_json),
                    scopes=["https://www.googleapis.com/auth/cloud-platform"],
                )
            else:
                credentials, _ = google.auth.default(
                    scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
            credentials.refresh(Request())
            return str(credentials.token)

        return await anyio.to_thread.run_sync(_refresh)

    @asynccontextmanager
    async def _audit(self, purpose: str) -> AsyncIterator[Any]:
        if self._session is None or self._organization_id is None:
            yield None
            return
        async with record_call(
            self._session,
            organization_id=self._organization_id,
            service=ExternalService.LLM,
            endpoint=f"vertex/{self.model}/{purpose}",
            request_summary={"model": self.model, "location": self._location},
        ) as call:
            yield call

    async def _complete(
        self,
        system_prompt: str,
        user_content: str,
        *,
        purpose: str,
        temperature: float | None = None,
    ) -> tuple[str, LLMUsage, dict[str, Any]]:
        payload = self.build_payload(system_prompt, user_content, temperature=temperature)
        token = await self._access_token()

        try:
            async with self._audit(purpose) as call:
                if self._client is not None:
                    response = await self._client.post(
                        self._endpoint,
                        json=payload,
                        headers={"Authorization": f"Bearer {token}"},
                    )
                else:
                    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                        response = await client.post(
                            self._endpoint,
                            json=payload,
                            headers={"Authorization": f"Bearer {token}"},
                        )
                if call is not None:
                    call.response_status = response.status_code
                if response.status_code >= 400:
                    raise LLMError(
                        "Vertex AI rejected the language model request",
                        detail={"status": response.status_code},
                    )
        except LLMError:
            raise
        except Exception as exc:
            raise LLMError("Could not reach Vertex AI Gemini") from exc

        body = response.json()
        try:
            parts = body["candidates"][0]["content"]["parts"]
            content = next(str(part["text"]) for part in parts if "text" in part)
        except (KeyError, IndexError, StopIteration, TypeError) as exc:
            raise LLMError("The Gemini response was missing its content") from exc

        usage_block = body.get("usageMetadata") or {}
        usage = LLMUsage(
            model=self.model,
            prompt_version=PROMPT_VERSION,
            input_tokens=usage_block.get("promptTokenCount")
            or usage_block.get("prompt_token_count"),
            output_tokens=usage_block.get("candidatesTokenCount")
            or usage_block.get("candidates_token_count"),
        )
        return content, usage, body

    async def generate_post(self, system_prompt: str, user_content: str) -> LLMResult:
        content, usage, body = await self._complete(
            system_prompt, user_content, purpose="generate_post"
        )
        return LLMResult(
            post=_parse_post(content),
            usage=usage,
            raw={"finish_reason": _vertex_finish_reason(body)},
        )

    async def classify_comments(
        self, system_prompt: str, user_content: str, expected: int
    ) -> ClassificationResult:
        content, usage, _ = await self._complete(
            system_prompt, user_content, purpose="classify_comments", temperature=0
        )
        return ClassificationResult(comments=_parse_classifications(content, expected), usage=usage)

    async def suggest_reply(self, system_prompt: str, user_content: str) -> ReplyResult:
        content, usage, _ = await self._complete(
            system_prompt, user_content, purpose="suggest_reply", temperature=0.3
        )
        return ReplyResult(suggestion=_parse_reply(content), usage=usage)


class GeminiAPILLMClient(LLMClient):
    """Direct Gemini generateContent client authenticated with a Google AI Studio API key."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        session: AsyncSession | None = None,
        organization_id: uuid.UUID | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self.model = model
        self._temperature = temperature
        self._session = session
        self._organization_id = organization_id
        self._client = client

    @property
    def _endpoint(self) -> str:
        return f"{self._base_url}/models/{self.model}:generateContent"

    def build_payload(
        self, system_prompt: str, user_content: str, *, temperature: float | None = None
    ) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_content}]}],
            "generationConfig": {
                "temperature": self._temperature if temperature is None else temperature,
                "responseMimeType": "application/json",
            },
        }

    @asynccontextmanager
    async def _audit(self, purpose: str) -> AsyncIterator[Any]:
        if self._session is None or self._organization_id is None:
            yield None
            return
        async with record_call(
            self._session,
            organization_id=self._organization_id,
            service=ExternalService.LLM,
            endpoint=f"gemini/{self.model}/{purpose}",
            request_summary={"model": self.model},
        ) as call:
            yield call

    async def _complete(
        self,
        system_prompt: str,
        user_content: str,
        *,
        purpose: str,
        temperature: float | None = None,
    ) -> tuple[str, LLMUsage, dict[str, Any]]:
        payload = self.build_payload(system_prompt, user_content, temperature=temperature)
        try:
            async with self._audit(purpose) as call:
                headers = {"x-goog-api-key": self._api_key}
                if self._client is not None:
                    response = await self._client.post(
                        self._endpoint, json=payload, headers=headers
                    )
                else:
                    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                        response = await client.post(
                            self._endpoint, json=payload, headers=headers
                        )
                if call is not None:
                    call.response_status = response.status_code
                if response.status_code >= 400:
                    raise LLMError(
                        "Gemini rejected the language model request",
                        detail={"status": response.status_code},
                    )
        except LLMError:
            raise
        except httpx.HTTPError as exc:
            raise LLMError("Could not reach Gemini") from exc

        try:
            body = response.json()
            parts = body["candidates"][0]["content"]["parts"]
            content = next(str(part["text"]) for part in parts if "text" in part)
        except (ValueError, KeyError, IndexError, StopIteration, TypeError) as exc:
            raise LLMError("The Gemini response was missing its content") from exc
        usage_block = body.get("usageMetadata") or {}
        usage = LLMUsage(
            model=self.model,
            prompt_version=PROMPT_VERSION,
            input_tokens=usage_block.get("promptTokenCount"),
            output_tokens=usage_block.get("candidatesTokenCount"),
        )
        return content, usage, body

    async def generate_post(self, system_prompt: str, user_content: str) -> LLMResult:
        content, usage, body = await self._complete(
            system_prompt, user_content, purpose="generate_post"
        )
        return LLMResult(
            post=_parse_post(content),
            usage=usage,
            raw={"finish_reason": _vertex_finish_reason(body)},
        )

    async def classify_comments(
        self, system_prompt: str, user_content: str, expected: int
    ) -> ClassificationResult:
        content, usage, _ = await self._complete(
            system_prompt, user_content, purpose="classify_comments", temperature=0
        )
        return ClassificationResult(comments=_parse_classifications(content, expected), usage=usage)

    async def suggest_reply(self, system_prompt: str, user_content: str) -> ReplyResult:
        content, usage, _ = await self._complete(
            system_prompt, user_content, purpose="suggest_reply", temperature=0.3
        )
        return ReplyResult(suggestion=_parse_reply(content), usage=usage)


class OpenAIResponsesLLMClient(LLMClient):
    """Local evaluation client using OpenAI's Responses API JSON mode.

    Provider-specific transport stays here; the generation, compliance, and approval layers continue
    to depend only on :class:`LLMClient`.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        session: AsyncSession | None = None,
        organization_id: uuid.UUID | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self.model = model
        self._session = session
        self._organization_id = organization_id
        self._client = client

    @property
    def _endpoint(self) -> str:
        return f"{self._base_url}/responses"

    def build_payload(self, system_prompt: str, user_content: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "input": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "text": {"format": {"type": "json_object"}},
        }

    @asynccontextmanager
    async def _audit(self, purpose: str) -> AsyncIterator[Any]:
        if self._session is None or self._organization_id is None:
            yield None
            return
        async with record_call(
            self._session,
            organization_id=self._organization_id,
            service=ExternalService.LLM,
            endpoint=f"openai/{self.model}/{purpose}",
            request_summary={"model": self.model},
        ) as call:
            yield call

    async def _complete(
        self, system_prompt: str, user_content: str, *, purpose: str
    ) -> tuple[str, LLMUsage, dict[str, Any]]:
        payload = self.build_payload(system_prompt, user_content)
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            async with self._audit(purpose) as call:
                if self._client is not None:
                    response = await self._client.post(
                        self._endpoint, json=payload, headers=headers
                    )
                else:
                    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                        response = await client.post(self._endpoint, json=payload, headers=headers)
                if call is not None:
                    call.response_status = response.status_code
                if response.status_code >= 400:
                    raise LLMError(
                        "OpenAI rejected the language model request",
                        detail={"status": response.status_code},
                    )
        except LLMError:
            raise
        except httpx.HTTPError as exc:
            raise LLMError("Could not reach OpenAI") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise LLMError("OpenAI returned an invalid response") from exc
        if not isinstance(body, dict):
            raise LLMError("OpenAI returned an invalid response")

        content = _openai_output_text(body)
        usage_block = body.get("usage") or {}
        usage = LLMUsage(
            model=self.model,
            prompt_version=PROMPT_VERSION,
            input_tokens=usage_block.get("input_tokens"),
            output_tokens=usage_block.get("output_tokens"),
        )
        return content, usage, body

    async def generate_post(self, system_prompt: str, user_content: str) -> LLMResult:
        content, usage, body = await self._complete(
            system_prompt, user_content, purpose="generate_post"
        )
        return LLMResult(
            post=_parse_post(content),
            usage=usage,
            raw={"status": body.get("status"), "response_id": body.get("id")},
        )

    async def classify_comments(
        self, system_prompt: str, user_content: str, expected: int
    ) -> ClassificationResult:
        content, usage, _ = await self._complete(
            system_prompt, user_content, purpose="classify_comments"
        )
        return ClassificationResult(comments=_parse_classifications(content, expected), usage=usage)

    async def suggest_reply(self, system_prompt: str, user_content: str) -> ReplyResult:
        content, usage, _ = await self._complete(
            system_prompt, user_content, purpose="suggest_reply"
        )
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


def _openai_output_text(body: dict[str, Any]) -> str:
    """Extract the assistant's JSON text from a Responses API result."""
    output = body.get("output")
    if not isinstance(output, list):
        raise LLMError("The OpenAI response was missing its output")
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        blocks = item.get("content")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if (
                isinstance(block, dict)
                and block.get("type") == "output_text"
                and isinstance(block.get("text"), str)
            ):
                return str(block["text"])
    raise LLMError("The OpenAI response was missing its text content")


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


def _vertex_finish_reason(body: dict[str, Any]) -> str | None:
    try:
        return str(body["candidates"][0].get("finishReason"))
    except (KeyError, IndexError, TypeError):
        return None


def get_llm_client(
    settings: Settings,
    *,
    session: AsyncSession | None = None,
    organization_id: uuid.UUID | None = None,
) -> LLMClient:
    """Pick a provider from config.

    With no GCP project configured we fall back to the fake rather than failing: the daily job should
    still produce a draft skeleton a human can work with, and local development needs no credentials.
    """
    if settings.ai_provider in {AIProvider.OPENAI, AIProvider.CUSTOM}:
        custom = settings.ai_provider is AIProvider.CUSTOM
        api_key = settings.custom_ai_api_key if custom else settings.openai_api_key
        if api_key is None:
            # Settings normally catches this; retain a defensive check for constructed test doubles.
            raise LLMError("Set OPENAI_API_KEY when AI_PROVIDER=openai")
        return OpenAIResponsesLLMClient(
            api_key=api_key.get_secret_value(),
            base_url=settings.custom_ai_base_url if custom else settings.openai_base_url,
            model=settings.custom_ai_text_model if custom else settings.openai_text_model,
            session=session,
            organization_id=organization_id,
        )
    if settings.ai_provider is AIProvider.GEMINI:
        if settings.gemini_api_key is None:
            raise LLMError("Set GEMINI_API_KEY when AI_PROVIDER=gemini")
        return GeminiAPILLMClient(
            api_key=settings.gemini_api_key.get_secret_value(),
            base_url=settings.gemini_base_url,
            model=settings.gemini_text_model,
            temperature=settings.llm_temperature,
            session=session,
            organization_id=organization_id,
        )
    if not settings.gcp_project:
        logger.warning("vertex_not_configured_using_fake")
        return FakeLLMClient()
    return VertexGeminiLLMClient(
        project=settings.gcp_project,
        location=settings.vertex_ai_location,
        model=settings.vertex_ai_gemini_model,
        temperature=settings.llm_temperature,
        service_account_json=(
            settings.vertex_service_account_json.get_secret_value()
            if settings.vertex_service_account_json
            else None
        ),
        session=session,
        organization_id=organization_id,
    )
