from __future__ import annotations

import base64
from dataclasses import dataclass
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import Settings
from app.modules.generation.service import _AssemblyPlan, _generate_motion_beats
from app.modules.generation.video_categories import VideoCategory, select_video_category
from app.modules.generation.video_treatment import Beat, EndCard, VideoTreatment
from app.modules.integrations.google_video import GoogleVeoApiKeyRenderer
from app.modules.integrations.label_fidelity import LabelFidelityReport
from app.modules.integrations.motion_qa import MotionReport
from app.modules.integrations.recipes import (
    RecipeResolution,
    RecipeSource,
    SerpApiRecipeResolver,
    TrustedRecipe,
)
from app.modules.integrations.vertex_video import VertexVeoVideoRenderer
from app.modules.integrations.video import RenderedVideo, VideoRequest, get_video_renderer
from app.modules.integrations.video_assembly import AssemblyRequest


@pytest.mark.asyncio
async def test_serpapi_recipe_uses_complete_json_ld_from_allowlisted_page() -> None:
    recipe_html = """
    <html><head>
      <link rel="canonical" href="https://www.liquor.com/recipes/test-cocktail">
      <script type="application/ld+json">
      {"@context":"https://schema.org","@type":"Recipe","name":"Test Highball",
       "publisher":{"name":"Liquor.com"},
       "recipeIngredient":["2 oz Test Spirit","4 oz soda water","1 lime wheel garnish"],
       "recipeInstructions":[{"@type":"HowToStep","text":"Add the spirit to an ice-filled glass."},
                              {"@type":"HowToStep","text":"Top with soda and garnish."}]}
      </script>
    </head></html>
    """

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "serpapi.com":
            return httpx.Response(
                200,
                json={
                    "organic_results": [
                        {
                            "link": "https://evil.example/fabricated",
                            "snippet": "A complete-looking but untrusted recipe",
                        },
                        {"link": "https://www.liquor.com/recipes/test-cocktail"},
                    ]
                },
            )
        return httpx.Response(200, text=recipe_html, headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        resolver = SerpApiRecipeResolver(
            "test-key",
            trusted_domains=["liquor.com"],
            client=client,
        )
        result = await resolver.resolve(
            product_name="Test Spirit", product_category="spirits", subcategory="vodka"
        )

    assert result.recipe is not None
    assert result.recipe.name == "Test Highball"
    assert result.recipe.source.domain == "www.liquor.com"
    assert result.recipe.source.canonical_url.endswith("/recipes/test-cocktail")
    assert result.recipe.ingredients[0] == "2 oz Test Spirit"


@pytest.mark.asyncio
async def test_serpapi_never_promotes_a_search_snippet_to_recipe_evidence() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "serpapi.com":
            return httpx.Response(
                200,
                json={
                    "organic_results": [
                        {
                            "link": "https://www.liquor.com/recipes/incomplete",
                            "snippet": "2 oz spirit, soda; combine and serve",
                        }
                    ]
                },
            )
        return httpx.Response(200, text="<html>No recipe data</html>", headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        resolver = SerpApiRecipeResolver(
            "test-key", trusted_domains=["liquor.com"], client=client
        )
        result = await resolver.resolve(product_name="Test", product_category="spirits")

    assert result.recipe is None
    assert result.reason_codes == ("trusted_page_has_no_complete_recipe",)


@pytest.mark.asyncio
async def test_vertex_first_frame_is_sent_with_event_and_camera() -> None:
    requests: list[dict[str, object]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = __import__("json").loads(request.content)
        requests.append(payload)
        if request.url.path.endswith(":predictLongRunning"):
            return httpx.Response(200, json={"name": "operations/test-1"})
        return httpx.Response(
            200,
            json={
                "done": True,
                "response": {
                    "videos": [{"gcsUri": "gs://video-output/result.mp4", "mimeType": "video/mp4"}]
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        renderer = VertexVeoVideoRenderer(
            project="project-1",
            location="us-central1",
            model="veo-3.1-fast-generate-001",
            output_bucket="video-output",
            poll_interval_seconds=0,
            client=client,
            access_token="test-token",
            gcs_downloader=lambda _: _async_bytes(b"video-bytes"),
        )
        rendered = await renderer.render_from_image(
            VideoRequest(
                product_name="Exact Bottle",
                category="spirits",
                first_frame_data=b"png-keyframe",
                first_frame_content_type="image/png",
                motion_event="condensation forms and moves down the glass",
                camera="push_in",
                seconds=4,
            )
        )

    start = requests[0]
    instance = start["instances"][0]  # type: ignore[index]
    assert instance["image"]["bytesBase64Encoded"] == base64.b64encode(b"png-keyframe").decode()  # type: ignore[index]
    assert instance["cameraControl"] == "push_in"  # type: ignore[index]
    assert "condensation forms" in instance["prompt"]  # type: ignore[operator]
    assert start["parameters"]["task"] == "imageToVideo"  # type: ignore[index]
    assert rendered.data == b"video-bytes"
    assert rendered.external_id == "operations/test-1"


async def _async_bytes(value: bytes) -> bytes:
    return value


def test_video_renderer_switch_selects_vertex_i2v() -> None:
    settings = Settings(
        video_i2v_enabled=True,
        gcp_project="project-1",
        vertex_ai_api_key=None,
        vertex_ai_video_model="veo-3.1-fast-generate-001",
        vertex_output_bucket="video-output",
    )
    assert isinstance(get_video_renderer(settings), VertexVeoVideoRenderer)


@pytest.mark.asyncio
async def test_google_api_key_video_animates_the_directed_first_frame() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"name": "operations/video-1"})
        if request.url.path.endswith("/operations/video-1"):
            return httpx.Response(
                200,
                json={
                    "done": True,
                    "response": {
                        "generateVideoResponse": {
                            "generatedSamples": [
                                {
                                    "video": {
                                        "uri": "https://generativelanguage.googleapis.com/video.mp4",
                                        "mimeType": "video/mp4",
                                    }
                                }
                            ]
                        }
                    },
                },
            )
        return httpx.Response(200, content=b"veo-video", headers={"content-type": "video/mp4"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        renderer = GoogleVeoApiKeyRenderer(
            api_key="test-api-key",
            model="veo-3.1-fast-generate-preview",
            poll_interval_seconds=0,
            client=client,
        )
        rendered = await renderer.render_from_image(
            VideoRequest(
                product_name="Exact Bottle",
                category="spirits",
                first_frame_data=b"directed-keyframe",
                first_frame_content_type="image/png",
                motion_event="condensation travels down the unchanged bottle",
                camera="push_in",
                seconds=3,
            )
        )

    payload = __import__("json").loads(requests[0].content)
    instance = payload["instances"][0]
    assert instance["image"]["bytesBase64Encoded"] == base64.b64encode(
        b"directed-keyframe"
    ).decode()
    assert "inlineData" not in instance["image"]
    assert "condensation travels" in instance["prompt"]
    assert payload["parameters"]["aspectRatio"] == "9:16"
    assert payload["parameters"]["durationSeconds"] == 4
    assert "numberOfVideos" not in payload["parameters"]
    assert "sampleCount" not in payload["parameters"]
    assert "personGeneration" not in payload["parameters"]
    assert requests[0].headers["x-goog-api-key"] == "test-api-key"
    assert rendered.data == b"veo-video"
    assert rendered.external_id == "operations/video-1"


def test_video_renderer_prefers_api_key_i2v_without_project_or_bucket() -> None:
    settings = Settings(
        video_i2v_enabled=True,
        vertex_ai_api_key="test-api-key",
        vertex_ai_video_model="veo-3.1-fast-generate-preview",
        gcp_project=None,
        vertex_output_bucket=None,
        media_bucket=None,
    )
    assert isinstance(get_video_renderer(settings), GoogleVeoApiKeyRenderer)


@dataclass
class _TrustedResolver:
    async def resolve(self, **_: object) -> RecipeResolution:
        return RecipeResolution(
            TrustedRecipe(
                name="Verified Serve",
                ingredients=("2 oz Test Spirit", "4 oz soda water"),
                steps=("Add spirit to ice.", "Top with soda."),
                glassware="highball",
                garnish=None,
                source=RecipeSource(
                    publisher="Trusted Publisher",
                    canonical_url="https://www.liquor.com/verified",
                    domain="www.liquor.com",
                    accessed_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
                ),
            ),
            (),
            1,
        )


@pytest.mark.asyncio
async def test_requested_mixology_category_consumes_trusted_recipe_resolution() -> None:
    product = SimpleNamespace(
        id="product-1",
        name="Test Spirit",
        category=SimpleNamespace(value="spirits"),
        subcategory="vodka",
        region=None,
        abv=None,
        size_ml=750,
        attributes={},
    )
    selection = await select_video_category(
        product=product,
        has_cutout=True,
        recipe_resolver=_TrustedResolver(),  # type: ignore[arg-type]
        settings=Settings(),
        recent_videos=[],
        target_date="2026-08-14",
        requested=VideoCategory.MIXOLOGY_TUTORIAL,
    )

    assert selection.category == VideoCategory.MIXOLOGY_TUTORIAL
    resolution = selection.evidence["recipe_resolution"]
    assert resolution["eligible"] is True
    assert resolution["recipe"]["source"]["domain"] == "www.liquor.com"


def _motion_plan() -> _AssemblyPlan:
    treatment = VideoTreatment(
        hook_text="A useful opening hook",
        format_key="product_reveal",
        motif="light_play",
        subject="product",
        premise="A product is revealed through two observable motion beats.",
        beats=[
            Beat(
                shot="The exact bottle in a cold macro composition.",
                event="condensation beads form and travel down the glass",
                on_screen_text="Cold detail",
                duration_seconds=3,
            ),
            Beat(
                shot="The exact bottle revealed against a dark set.",
                event="a narrow light travels across the unchanged label",
                on_screen_text="The reveal",
                duration_seconds=3,
            ),
        ],
        end_card=EndCard(
            store_name="Westford Wines & Spirits",
            store_location="Westford, Massachusetts",
            compliance_line="21+ only. Please drink responsibly.",
        ),
    )
    return _AssemblyPlan(
        request=AssemblyRequest(treatment=treatment, keyframes=[b"frame-1", b"frame-2"]),
        meta={},
        source_cutout=b"source-cutout",
    )


class _FakeI2V:
    name = "fake-i2v"
    fidelity_threshold = 0.78
    max_attempts = 1

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.requests: list[VideoRequest] = []

    async def render_from_image(self, request: VideoRequest) -> RenderedVideo:
        self.requests.append(request)
        if self.fail:
            raise RuntimeError("provider unavailable")
        return RenderedVideo(
            data=f"clip-{len(self.requests)}".encode(),
            content_type="video/mp4",
            model="fake-motion",
            prompt=request.motion_event or "",
            seconds=request.seconds,
            size=request.size,
        )


def _patch_motion_qa(monkeypatch: pytest.MonkeyPatch, *, fidelity_passed: bool) -> None:
    monkeypatch.setattr(
        "app.modules.generation.service.measure_label_fidelity",
        lambda *_args, **_kwargs: LabelFidelityReport(
            0.9 if fidelity_passed else 0.4,
            1.0,
            (0.9,) if fidelity_passed else (0.4,),
            True,
            0.78,
            fidelity_passed,
        ),
    )
    monkeypatch.setattr(
        "app.modules.generation.service.measure",
        lambda *_args, **_kwargs: MotionReport(20.0, 4.0, 0, 120, True),
    )


@pytest.mark.asyncio
async def test_motion_engine_animates_every_beat_from_its_keyframe(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _patch_motion_qa(monkeypatch, fidelity_passed=True)
    plan = _motion_plan()
    renderer = _FakeI2V()

    result = await _generate_motion_beats(
        renderer,  # type: ignore[arg-type]
        plan,
        VideoRequest(product_name="Exact Bottle", category="spirits"),
    )

    assert result["accepted_beats"] == 2
    assert plan.request.motion_clips == [b"clip-1", b"clip-2"]
    assert renderer.requests[0].first_frame_data == b"frame-1"
    assert renderer.requests[1].motion_event == "a narrow light travels across the unchanged label"


@pytest.mark.asyncio
async def test_motion_engine_provider_failure_falls_back_per_beat(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _patch_motion_qa(monkeypatch, fidelity_passed=True)
    plan = _motion_plan()

    result = await _generate_motion_beats(
        _FakeI2V(fail=True),  # type: ignore[arg-type]
        plan,
        VideoRequest(product_name="Exact Bottle", category="spirits"),
    )

    assert result["accepted_beats"] == 0
    assert result["fallback_beats"] == 2
    assert plan.request.motion_clips == [None, None]


@pytest.mark.asyncio
async def test_motion_engine_rejects_label_drift_and_keeps_keyframe_fallback(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _patch_motion_qa(monkeypatch, fidelity_passed=False)
    plan = _motion_plan()

    result = await _generate_motion_beats(
        _FakeI2V(),  # type: ignore[arg-type]
        plan,
        VideoRequest(product_name="Exact Bottle", category="spirits"),
    )

    assert result["accepted_beats"] == 0
    assert plan.request.motion_clips == [None, None]
    assert {attempt["reason"] for attempt in result["attempts"]} == {"label_fidelity_rejected"}
