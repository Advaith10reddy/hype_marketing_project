"""Trusted recipe discovery through SerpApi plus canonical source-page verification.

Search results are discovery hints, never evidence. A recipe is returned only after this module has
fetched an HTTPS page on the configured allowlist and extracted a complete schema.org Recipe object
from that page. The model is never asked to fill in missing quantities or steps.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)

SERPAPI_SEARCH_URL = "https://serpapi.com/search.json"
_MAX_PAGE_BYTES = 2_000_000
_MAX_REDIRECTS = 3
_SPACE = re.compile(r"\s+")
_MEASURE = re.compile(
    r"(?:\d|\b(?:one|two|three|half|quarter)\b|\b(?:oz|ounce|ml|cl|dash|drop|tsp|tbsp|cup|part)s?\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class RecipeSource:
    publisher: str
    canonical_url: str
    domain: str
    accessed_at: datetime

    def as_dict(self) -> dict[str, str]:
        return {
            "publisher": self.publisher,
            "canonical_url": self.canonical_url,
            "domain": self.domain,
            "accessed_at": self.accessed_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class TrustedRecipe:
    name: str
    ingredients: tuple[str, ...]
    steps: tuple[str, ...]
    glassware: str | None
    garnish: str | None
    source: RecipeSource

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ingredients": list(self.ingredients),
            "steps": list(self.steps),
            "glassware": self.glassware,
            "garnish": self.garnish,
            "source": self.source.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class RecipeResolution:
    recipe: TrustedRecipe | None
    reason_codes: tuple[str, ...]
    candidates_checked: int

    @property
    def eligible(self) -> bool:
        return self.recipe is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "recipe": self.recipe.as_dict() if self.recipe else None,
            "reason_codes": list(self.reason_codes),
            "candidates_checked": self.candidates_checked,
        }


class RecipeResolver(Protocol):
    async def resolve(
        self, *, product_name: str, product_category: str, subcategory: str | None = None
    ) -> RecipeResolution: ...


class NullRecipeResolver:
    async def resolve(
        self, *, product_name: str, product_category: str, subcategory: str | None = None
    ) -> RecipeResolution:
        return RecipeResolution(None, ("recipe_discovery_not_configured",), 0)


class _RecipeHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_json_ld = False
        self.current: list[str] = []
        self.json_ld: list[str] = []
        self.canonical_url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.casefold(): value for name, value in attrs}
        if tag.casefold() == "script" and (values.get("type") or "").casefold() == "application/ld+json":
            self.in_json_ld = True
            self.current = []
        if tag.casefold() == "link" and (values.get("rel") or "").casefold() == "canonical":
            self.canonical_url = values.get("href")

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "script" and self.in_json_ld:
            self.json_ld.append("".join(self.current))
            self.current = []
            self.in_json_ld = False

    def handle_data(self, data: str) -> None:
        if self.in_json_ld:
            self.current.append(data)


def _clean_text(value: Any, *, limit: int) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("text") or ""
    return _SPACE.sub(" ", str(value or "")).strip()[:limit]


def _normalise_domain(value: str) -> str:
    candidate = value.strip().casefold().rstrip(".")
    if "://" in candidate:
        candidate = (urlparse(candidate).hostname or "").casefold().rstrip(".")
    if candidate.startswith("www."):
        candidate = candidate[4:]
    if not candidate or "." not in candidate:
        raise ValueError("trusted recipe domains must be public DNS names")
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return candidate
    raise ValueError("IP addresses cannot be trusted recipe domains")


def _host_allowed(host: str | None, domains: tuple[str, ...]) -> bool:
    if not host:
        return False
    value = host.casefold().rstrip(".")
    if value.startswith("www."):
        value = value[4:]
    return any(value == domain or value.endswith(f".{domain}") for domain in domains)


def _safe_url(value: str, domains: tuple[str, ...]) -> str | None:
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.casefold() != "https" or not _host_allowed(parsed.hostname, domains):
        return None
    if parsed.username or parsed.password or port not in {None, 443}:
        return None
    return urlunparse(("https", parsed.netloc, parsed.path or "/", "", parsed.query, ""))


def _walk_json(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _is_recipe(node: dict[str, Any]) -> bool:
    node_type = node.get("@type")
    values = node_type if isinstance(node_type, list) else [node_type]
    return any(str(value).casefold() == "recipe" for value in values)


def _instruction_steps(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        parts = re.split(r"(?:\r?\n|(?<=\.)\s+(?=[A-Z]))", value)
        return tuple(text for item in parts if (text := _clean_text(item, limit=500)))
    if isinstance(value, list):
        steps: list[str] = []
        for item in value:
            if isinstance(item, dict) and isinstance(item.get("itemListElement"), list):
                steps.extend(_instruction_steps(item["itemListElement"]))
            else:
                text = _clean_text(item, limit=500)
                if text:
                    steps.append(text)
        return tuple(steps)
    text = _clean_text(value, limit=500)
    return (text,) if text else ()


def _publisher(node: dict[str, Any], host: str) -> str:
    for key in ("publisher", "author", "brand"):
        value = node.get(key)
        if isinstance(value, list) and value:
            value = value[0]
        text = _clean_text(value, limit=120)
        if text:
            return text
    return host


def _additional_property(node: dict[str, Any], name: str) -> str | None:
    values = node.get("additionalProperty")
    if not isinstance(values, list):
        values = [values] if isinstance(values, dict) else []
    for value in values:
        if not isinstance(value, dict):
            continue
        if _clean_text(value.get("name"), limit=80).casefold() != name.casefold():
            continue
        text = _clean_text(value.get("value"), limit=100)
        if text:
            return text
    return None


def _extract_recipe(html: str, *, page_url: str, domains: tuple[str, ...]) -> TrustedRecipe | None:
    parser = _RecipeHTMLParser()
    parser.feed(html)
    canonical = _safe_url(urljoin(page_url, parser.canonical_url or page_url), domains) or page_url
    host = (urlparse(canonical).hostname or "").casefold()

    for block in parser.json_ld:
        try:
            parsed = json.loads(block)
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _walk_json(parsed):
            if not _is_recipe(node):
                continue
            name = _clean_text(node.get("name"), limit=160)
            raw_ingredients = node.get("recipeIngredient")
            ingredients = (
                tuple(
                    text
                    for item in raw_ingredients
                    if (text := _clean_text(item, limit=240))
                )
                if isinstance(raw_ingredients, list)
                else ()
            )
            steps = _instruction_steps(node.get("recipeInstructions"))
            measured = sum(bool(_MEASURE.search(item)) for item in ingredients)
            if (
                not name
                or len(ingredients) < 2
                or not steps
                or measured / len(ingredients) < 0.6
            ):
                continue
            glassware = _additional_property(node, "glassware")
            garnish = next(
                (item for item in ingredients if "garnish" in item.casefold()), None
            )
            return TrustedRecipe(
                name=name,
                ingredients=ingredients,
                steps=steps,
                glassware=glassware,
                garnish=garnish,
                source=RecipeSource(
                    publisher=_publisher(node, host),
                    canonical_url=canonical,
                    domain=host,
                    accessed_at=datetime.now(UTC),
                ),
            )
    return None


class SerpApiRecipeResolver:
    def __init__(
        self,
        api_key: str,
        *,
        trusted_domains: list[str],
        timeout_seconds: float = 12.0,
        max_results: int = 5,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("SerpApi recipe resolver requires an API key")
        self._api_key = api_key
        self._domains = tuple(dict.fromkeys(_normalise_domain(value) for value in trusted_domains))
        if not self._domains:
            raise ValueError("SerpApi recipe resolver requires trusted domains")
        self._timeout = timeout_seconds
        self._max_results = max_results
        self._client = client

    def _search_params(
        self, *, product_name: str, product_category: str, subcategory: str | None
    ) -> dict[str, Any]:
        product = _clean_text(product_name, limit=120)
        category = _clean_text(subcategory or product_category, limit=80)
        sites = " OR ".join(f"site:{domain}" for domain in self._domains)
        return {
            "engine": "google",
            "api_key": self._api_key,
            "q": f'"{product}" {category} cocktail recipe ({sites})',
            "hl": "en",
            "gl": "us",
            "num": self._max_results,
            "safe": "active",
            "no_cache": "false",
        }

    async def _fetch_page(self, client: httpx.AsyncClient, url: str) -> tuple[str, str] | None:
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            response = await client.get(current, follow_redirects=False)
            if response.status_code in {301, 302, 303, 307, 308}:
                target = _safe_url(urljoin(current, response.headers.get("location") or ""), self._domains)
                if target is None:
                    return None
                current = target
                continue
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").casefold()
            if "text/html" not in content_type:
                return None
            if len(response.content) > _MAX_PAGE_BYTES:
                return None
            return current, response.text
        return None

    async def resolve(
        self, *, product_name: str, product_category: str, subcategory: str | None = None
    ) -> RecipeResolution:
        reasons: list[str] = []
        checked = 0
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout),
            headers={"User-Agent": "PourCastRecipeVerifier/1.0"},
        )
        try:
            try:
                search = await client.get(
                    SERPAPI_SEARCH_URL,
                    params=self._search_params(
                        product_name=product_name,
                        product_category=product_category,
                        subcategory=subcategory,
                    ),
                )
                search.raise_for_status()
                payload = search.json()
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning(
                    "recipe_search_failed", extra={"reason": type(exc).__name__}
                )
                return RecipeResolution(None, ("recipe_search_failed",), 0)

            results = payload.get("organic_results") if isinstance(payload, dict) else None
            links: list[str] = []
            if isinstance(results, list):
                for item in results:
                    if not isinstance(item, dict):
                        continue
                    link = item.get("link")
                    safe = _safe_url(str(link), self._domains) if link else None
                    if safe and safe not in links:
                        links.append(safe)
                    if len(links) >= self._max_results:
                        break
            if not links:
                return RecipeResolution(None, ("no_trusted_recipe_search_result",), 0)

            for link in links:
                checked += 1
                try:
                    fetched = await self._fetch_page(client, link)
                except httpx.HTTPError:
                    reasons.append("trusted_recipe_page_fetch_failed")
                    continue
                if fetched is None:
                    reasons.append("trusted_recipe_page_rejected")
                    continue
                final_url, html = fetched
                recipe = _extract_recipe(html, page_url=final_url, domains=self._domains)
                if recipe is not None:
                    return RecipeResolution(recipe, (), checked)
                reasons.append("trusted_page_has_no_complete_recipe")
            return RecipeResolution(None, tuple(dict.fromkeys(reasons)), checked)
        finally:
            if owns_client:
                await client.aclose()


def get_recipe_resolver(settings: Settings) -> RecipeResolver:
    if not settings.recipe_discovery_enabled:
        return NullRecipeResolver()
    if not settings.serpapi_api_key:
        logger.warning("recipe_discovery_missing_serpapi_key")
        return NullRecipeResolver()
    if not settings.recipe_trusted_domains:
        logger.warning("recipe_discovery_missing_trusted_domains")
        return NullRecipeResolver()
    return SerpApiRecipeResolver(
        settings.serpapi_api_key,
        trusted_domains=settings.recipe_trusted_domains,
        timeout_seconds=settings.recipe_fetch_timeout_seconds,
        max_results=settings.recipe_search_max_results,
    )


__all__ = [
    "NullRecipeResolver",
    "RecipeResolution",
    "RecipeResolver",
    "RecipeSource",
    "SerpApiRecipeResolver",
    "TrustedRecipe",
    "get_recipe_resolver",
]
