# Video Pipeline V2 — Investigation and Design

Status: **implemented behind feature flags; review and production hardening pending**  
Last updated: 2026-08-15  
Scope: video/reel generation only

## Executive decision

The current renderer is behaving as implemented, but its preferred path is the wrong architecture for marketing video: it renders one still per beat and applies FFmpeg zoom/pan motion. The only component capable of generating motion inside a shot—the video model—is invoked only after that assembly path is unavailable or fails.

V2 should keep the existing product selection, concept machinery, directed keyframe generation, deterministic text, compliance checks, and human review. The principal change is to treat every directed keyframe as the first-frame condition for a short image-to-video (I2V) clip. The initial provider will be Vertex AI Veo 3.1, not OpenAI or Higgsfield. Supporting visuals may be generated; the only required supplied product asset is the exact bottle cutout. Recipe-dependent content must be gated on a verified recipe from an approved, trusted source discovered through SerpAPI. SerpAPI snippets are not evidence.

This design also makes category, story payload, evidence, audio, and QA first-class. Part D maps to the category/treatment phase and Part E maps to the licensed-audio/rhythm phase. Credentials remain outside source control. Local test credentials are read from the ignored service `.env`; deployed credentials still belong in the platform secret mechanism.

One constraint needs to be stated plainly: an unconstrained generative video model cannot mathematically guarantee that every bottle or label pixel remains exact. First-frame conditioning improves fidelity but does not guarantee it. V2 therefore samples and rejects drifting clips, falls back per beat, and retains deterministic exact-cutout rendering as the terminal safe path. A later protected-product compositor is the strongest way to combine genuine surrounding motion with pixel-controlled product imagery.

---

## 1. Current-state trace

### 1.1 API-triggered video generation

```text
POST /generation/drafts/{draft_id}/generate-video
  services/api/app/modules/generation/router.py:184
    |
    +-- build effective organization settings
    +-- construct image renderer
    +-- optionally construct video renderer
    |
    v
generate_video_for_draft(...)
  services/api/app/modules/generation/service.py:1357
    |
    +-- require draft type REEL or VIDEO and a selected product
    |     service.py:1381-1389
    +-- load product, theme and generation context
    +-- _plan_video_assembly(...)
    |     service.py:1437
    |       |
    |       +-- require a local bottle cutout and directed image renderer
    |       |     service.py:701-729
    |       +-- select_concept(...)
    |       |     service.py:740
    |       +-- build fallback treatment, then ask the LLM for a treatment
    |       |     service.py:754-763
    |       +-- render one still keyframe for each beat
    |       |     service.py:786-793
    |       +-- return AssemblyRequest(treatment, keyframes)
    |             service.py:803-815
    |
    +-- _render_social_video(...)
    |     service.py:1450
    |       |
    |       +-- PREFERRED: VideoAssemblyRenderer.assemble(...)
    |       |     service.py:582-589
    |       |       |
    |       |       +-- stamp deterministic text onto each still
    |       |       |     integrations/video_assembly.py:182-256
    |       |       +-- loop still and apply zoompan for beat duration
    |       |       |     video_assembly.py:387-415
    |       |       +-- concatenate with hard cuts
    |       |       |     video_assembly.py:418-463
    |       |       +-- add silent AAC/anullsrc when audio_path is absent
    |       |       |     video_assembly.py:418-463
    |       |       +-- encode 720x1280, 30 fps, H.264/AAC
    |       |             video_assembly.py:36-39, 469-547
    |       |
    |       +-- FALLBACK ONLY: video_renderer.render(...)
    |       |     service.py:603-606
    |       |       +-- OpenAI POST /videos, poll, download
    |       |             integrations/openai_media.py:275+
    |       +-- run motion measurement
    |       |     service.py:619-622
    |       +-- store AI-generated/unverified asset
    |             service.py:624-644
    |
    +-- save asset IDs and generation metadata on the draft
          service.py:1472+
```

The significant inversion is at `service.py:582-606`: the still-image assembly succeeds under normal conditions, so the actual video model is normally never called. Tests currently enforce this behavior: `services/api/tests/test_video_pipeline.py:536-618` asserts that the video renderer is not called when assembly works; `:621-669` permits the direct clip only when assembly is impossible.

### 1.2 Automatic/weekly draft generation is a separate gap

`create_draft(...)` applies the commercial/local-cutout eligibility path at `service.py:877-898` and `:985-1018`, selects a product at `:998-1041`, builds context/copy at `:1065-1097`, and chooses cleared existing assets at `:1099-1104`. Its video branch is at `:1135-1172`, but it only renders when a `video_renderer` is supplied.

The worker call at `services/api/app/workers/router.py:282` supplies image rendering and storage but not a video renderer. Therefore weekly `PostType.VIDEO` planning at `workers/router.py:275-297` can create a video draft without producing an MP4. This was not explicit in the supplied problem statement.

### 1.3 Current concept selection

`services/api/app/modules/generation/video_concepts.py` defines 37 `VideoFormat` records plus independent format-family, subject, and motif axes. Selection occurs in `select_concept(...)` at `:756-831`. Diversity is applied through recent format/motif/subject history; current windows are format mix 8, motif 4, and subject 3 at `:639-649`. The chosen format's `beats` metadata is recorded, but it does not constrain treatment beat count.

Recent signatures persisted by `services/api/app/modules/generation/service.py:848-874` contain format, family, motif, and subject. There is no category dimension.

### 1.4 Exact treatment schema in use

The runtime Pydantic schema is in `services/api/app/modules/generation/video_treatment.py:183-265`:

```jsonc
{
  "hook_text": "string, 4..64 chars",
  "format_key": "string, 2..60 chars",
  "motif": "string, 2..40 chars",
  "subject": "string, 2..20 chars",
  "premise": "string, 10..300 chars",
  "beats": [
    {
      "shot": "string, 8..340 chars",
      "event": "string, 6..240 chars; dead-event phrases rejected",
      "camera": "hold | push_in | pull_out | pan_left | pan_right | tilt_up | tilt_down",
      "on_screen_text": "optional string, max 64 chars",
      "duration_seconds": "number, default 3, 1.5..6"
    }
  ],
  "end_card": {
    "store_name": "string, 2..80 chars",
    "store_location": "string, 2..80 chars",
    "compliance_line": "string, 2..160 chars",
    "cta": "string, default 'Find It In Store', 2..40 chars",
    "duration_seconds": "number, default 2, 1..4"
  },
  "avoid": ["up to 10 strings"]
}
```

There must be 2–4 beats and total runtime must be 6–20 seconds (`video_treatment.py:66-68, 231-265`). When the first beat has no text, `hook_text` is copied into it. The deterministic fallback at `:268-318` is two 3-second product-beauty beats. It has no information/evidence or audio model.

### 1.5 Exact current keyframe prompt template

`services/api/app/modules/integrations/renderer.py:1057-1086` builds the integrated keyframe prompt with this shape (values are substituted from the render request and beat):

```text
Create a clean vertical social-video keyframe using the supplied product cutout as the exact
product reference. Preserve the bottle/can/package silhouette, cap, label, logo, colors,
and all visible packaging details. Do not redraw, relabel, crop through, duplicate, bend,
or distort the product.

{scene/beat brief}

Render the decisive visual state at the culmination of the event. The result is a single
still frame, not a collage, storyboard, contact sheet, or before/after split.

Keep all generated typography out of the image. Leave room for deterministic code-rendered
overlay text and the final end card. Picture only; no captions, logos, watermarks, UI,
or invented packaging text.

{global avoid/compliance clauses}

Output composition: 9:16 vertical, premium retail-advertising finish, clear product separation,
and mobile-safe framing.
```

The beat brief generated at `renderer.py:779-787` is effectively:

```text
Shot: {beat.shot}
Event culmination: {beat.event}
```

The wording “culmination” is important. Part C requires this renderer to stay exactly as-is in the first motion-engine phase, so Phase 1 can feed this image into I2V without changing it. However, it is semantically a final state, not a starting state. V2 treatment/keyframe work must later split `start_state` from `event`; otherwise some clips will be asked to animate an event after the image already shows its result.

### 1.6 Current motion QA

`services/api/app/modules/integrations/motion_qa.py` samples frames and measures peak/mean luminance delta plus scene-cut count. The default peak delta threshold is 8 (`:31`), measurement is at `:86-149`, and failure descriptions at `:152-175` only diagnose frozen output or missing cuts. Compliance consumes this result at `compliance/service.py:32-66, 105-118` and `compliance/checker.py:556-573`.

It can detect a truly frozen file. It cannot distinguish an animated slideshow from subject motion, and it does not inspect label drift, temporal warping, audio, claims, or overlay safety.

### 1.7 Hardcoded assumptions blocking G1–G5

| Assumption | Location | Impact |
|---|---|---|
| Still assembly is preferred; real video is fallback | `generation/service.py:582-606` | Inverts G1 architecture. |
| One still per beat | `generation/service.py:786-793` | Beat events cannot occur inside a shot. |
| “Event culmination” is rendered | `integrations/renderer.py:779-787, 1057-1086` | Image is an end state, not a clean motion seed. |
| Hold is still animated as a small push | `integrations/video_assembly.py:58-66` | No intentional static shot; motion vocabulary is camera-only. |
| Hard cuts only | `video_assembly.py:418-463` | No transition/rhythm model. |
| Missing audio becomes silent AAC | `video_assembly.py:418-463` | Output is technically muxed but perceptually silent. |
| `AssemblyRequest.audio_path` has no producer | `video_assembly.py:82-93`; app call sites | Audio is not a pipeline stage. |
| 720x1280/30 fps fixed | `video_assembly.py:36-39` | No 16:9 or platform-specific master. |
| Treatment is 2–4 beats, 1.5–6 s, 6–20 s total | `video_treatment.py:66-68, 183-265` | Hook pacing cannot reach 0.4–1.2 s without trim/edit semantics. |
| Fallback is two uniform 3 s beauty beats | `video_treatment.py:268-318` | No story or useful payload. |
| Global no-person/hand/body/bar/party policy | `video_concepts.py:21-22`; `video_treatment.py:328-390`; renderer prompts | Blocks Mixology, many ASMR shots, and Bartender Spotlights. |
| One local product cutout is required | `generation/service.py:701-729` | No semantic supporting-asset plan. |
| Provider factory supports OpenAI/custom only for video | `integrations/video.py:136-176` | `vertex_ai_video_model` config is present but unused. |
| HTTP worker timeout is 120 s | `services/api/Dockerfile:54` | Long-running video operations can outlive the request. |
| Worker does not inject video renderer | `workers/router.py:282` | Automatic video drafts may have no rendered video. |
| QA is luminance and cuts only | `integrations/motion_qa.py` | Slideshow, drift, audio, and temporal failures pass. |
| Publisher platform enum is Instagram/Facebook/TikTok | `integrations/models.py:25-29` | YouTube, website, and Pinterest publishing are not integrated. |

### 1.8 Asset and data inventory

Available now:

- An exact local bottle/product cutout resolved by SKU/stock code; PNG, JPEG, and WebP are supported (`integrations/cutouts.py:1-115`).
- Product fields: SKU, name, category, subcategory, brand, region, ABV, size, cost, price, active state, and open-ended attributes (`catalog/models.py:42-69`).
- A render context containing product/store/platform/campaign data and a limited allowlist of facts such as tasting notes, awards, and pairing attributes (`generation/service.py:77-92, 277-397`).
- A palette extracted from visible cutout pixels at render time (`integrations/renderer.py:790-831`); it is not stored as normalized catalog data.
- Generic image/video asset records with source, rights, dimensions/duration, tags, and notes (`assets/models.py:52-87`).
- Future store video is expected from the user, but is not required for this phase.

Missing or insufficient:

| Category | Missing evidence/data | Visual/audio handling in V2 |
|---|---|---|
| Mixology / Tutorials | Normalized recipe, exact measures, steps, canonical trusted source | Discover and verify recipe; generate glassware, ingredients, environment, and clearly adult hands where the approved category policy permits. |
| ASMR / Sensory | Sound assets, sound licenses/provenance, material/prop plan | Generate ice, glass, condensation, liquid/environment imagery; generate or license SFX/music with provenance. |
| Food & Occasion Pairing | Source-backed pairing claim and recipe/food facts | Generate food and environment only after evidence resolves. |
| Tasting / Educational | Normalized verified facts with source IDs | Use catalog facts only when provenance is adequate; otherwise retrieve approved sources or mark the category ineligible. |
| Bartender Spotlights | Filmed adult bartender, verified identity/age, signed talent release, venue permission, and usable dialogue/biography | A generated fictional person may support a separately named `bartender_craft_demo`, but cannot truthfully be presented as a real spotlight or industry credential. True Spotlights remain ineligible until cleared footage and releases exist. |

The current asset schema also lacks semantic roles (`hero_cutout`, `glassware`, `ingredient`, `motion_plate`, `music`, `sfx`), recipe provenance, human release/license metadata, and audio as an asset type. Supporting visuals do not need to be supplied manually under the revised requirement, but the pipeline still needs an explicit generated-asset plan and provenance.

---

## 2. Gap analysis against G1–G5

| Goal | Current state | Gap | V2 response |
|---|---|---|---|
| G1 — Real motion | Zoom/pan over stills; direct video only on failure | Events are visually impossible; viewers perceive a slideshow | Per-beat first-frame I2V, motion-specific prompts, residual-motion QA, per-beat fallback |
| G2 — Story | `shot`, `event`, `camera`, text, duration | No narrative role, viewer promise, evidence, or payoff | Category story contracts and information payload/evidence per beat |
| G3 — Audio | Silent AAC unless an unused `audio_path` is supplied | No music/SFX/VO producer or beat grid | Continuous audio plan, provenance, analysis grid, edit timing, loudness QA |
| G4 — Categories | 37 aesthetic formats plus motif/subject | Requested categories have different evidence, asset, story, and compliance requirements | Category above format; eligibility and policy profiles before format scoring |
| G5 — Preserve controls | Cutout reference, code text, compliance, manual review exist | Generative motion can warp labels; compliance is globally over-broad; QA is weak | Reject drift, deterministic post-I2V text, category policy gates, evidence checks, manual review retained |

The five categories should not be added as five more `VideoFormat` values. A category defines the viewer promise, evidence prerequisites, allowed scene semantics, audio grammar, runtime, and legal policy. Formats remain reusable execution patterns scoped/tagged to eligible categories.

---

## 3. Proposed target architecture

### 3.1 Stage-by-stage flow

```text
product + requested/automatic category
  |
  v
category eligibility and evidence resolution
  |-- exact bottle cutout exists
  |-- trusted recipe or factual evidence exists when required
  |-- organization/legal policy permits the category
  |-- provider capability permits requested people/motion
  |
  v
category-aware concept selection
  |-- existing format/family/motif/subject scores
  |-- category compatibility hard gate
  |-- category and existing recency penalties
  |
  v
story treatment V2
  |-- viewer promise + narrative roles + information payload
  |-- evidence IDs + start state + event + motion intent
  |-- audio cues + variable edit-duration policy
  |
  v
asset plan/resolution
  |-- exact supplied bottle cutout
  |-- generated supporting scene/props/adult characters as policy allows
  |-- future cleared store footage when supplied
  |
  v
existing directed keyframe generation
  |-- clean 9:16 image; no AI typography
  |-- Phase 1 reuses current renderer unchanged
  |
  v
per-beat Vertex Veo first-frame I2V operation
  |-- event + camera compiled into motion prompt
  |-- 4 s provider clip, trimmed/re-timed to edit grid
  |
  +--> per-clip decode/safety/fidelity/temporal/motion QA
  |       |-- pass -> accept clip
  |       +-- fail -> retry/fallback for only that beat
  |
  v
audio production and beat-grid extraction
  |-- one continuous music bed; optional VO; category SFX
  |-- licensed/generated provenance stored
  |
  v
edit assembly
  |-- variable cuts snapped to audio/narrative grid
  |-- deterministic text rendered after generative video
  |-- deterministic end card; mixed I2V/fallback beats supported
  |
  v
final QA
  |-- motion/slideshow, label, temporal, audio, overlay, claims, safety
  |
  v
AI_GENERATED + UNVERIFIED + needs_manual_asset=true
  |
  v
human approval -> publish
```

### 3.2 Category placement and selection

Category sits above format:

```text
Category policy/eligibility
  -> eligible existing formats
     -> motif
        -> subject
```

Selection rules:

1. Resolve hard eligibility before scoring. Missing trusted recipe removes Mixology; missing source-backed facts removes Pairing/Educational. Do not ask the LLM to fill gaps.
2. Filter the existing 37 formats by `allowed_categories`/capability tags. Extend rather than replace `select_concept(...)`.
3. Apply a recent-category window independently from existing format/family/motif/subject penalties. A starting proposal is 4 recent categories, but this is a configurable product decision, not a baked-in constant.
4. Persist `category`, policy profile/version, evidence IDs, and selection scores with the current concept signature.
5. Classify requirements as `supplied`, `generated`, `evidence`, `licensed`, or `rights_document`. A generated glass/ingredient/food/environment requirement is satisfied by an enabled generator capability; it does not require a file to exist before selection. Bottle cutouts, trusted evidence, licensed audio, real-person footage, and releases cannot be fabricated this way.
6. Evaluate every category candidate into an `EligibilityResult(category, eligible, reason_codes, details)` and log/persist skipped reasons without secrets. Stable reason codes include `missing_cutout`, `missing_trusted_recipe`, `missing_verified_facts`, `policy_disabled`, `provider_capability_missing`, `licensed_audio_unavailable`, `missing_human_footage`, `missing_talent_release`, and `missing_venue_permission`.
7. If the requested category is ineligible, return a structured reason for explicit requests. Automatic generation may choose the next eligible category rather than invent inputs.

### 3.3 Application-owned templates

Templates should be versioned application data, not vendor-native templates. A `VideoTemplate` defines:

- category and compatible format families;
- narrative slots such as hook, demonstration, evidence, turn, payoff, CTA;
- allowed beat-count/runtime ranges;
- required evidence and asset roles;
- compliance and person-generation profile;
- audio profile and cue expectations;
- deterministic overlay layout/safe areas;
- provider settings and prompt compiler version.

The provider adapter compiles the template/treatment into Vertex parameters. This prevents vendor lock-in and makes templates testable. Marketing can add template versions without weakening evidence or compliance gates.

### 3.4 Motion engine and exact-product strategy

For each beat:

1. Use its directed keyframe as Veo `image`/first frame.
2. Compile `event`, `camera`, subject motion, environment motion, and negative constraints into a motion-only prompt. The prompt must say that the source image is frame zero, packaging identity is immutable, no new typography is allowed, and no cuts/scene changes occur inside the clip.
3. Generate video-only initially. Per-beat native audio tends to create discontinuous edits; the edit should own one continuous audio plan.
4. Sample the result and compare the visible bottle/label to the source cutout. Reject drift before assembly.
5. Overlay all text after I2V, never before it.

Phase 1 fallback chain, per beat:

```text
Veo 3.1 Fast I2V
  -> transient error: bounded retry with backoff
  -> decode/motion/fidelity failure: one constrained regeneration
  -> optional Veo 3.1 quality attempt when rollout policy allows
  -> current deterministic keyframe + Ken Burns clip
```

The edit can contain accepted I2V clips and deterministic fallbacks together, so one failed beat never discards the whole video. If the final FFmpeg assembly fails, the job fails with a recoverable structured error; returning an unvalidated provider file as a whole-video fallback is not acceptable. The legacy all-Ken-Burns variant remains available behind the experiment flag and is the terminal content fallback.

Future protected-product mode should generate a bottle-free motion plate and composite/track the exact cutout above it. This gives a stronger pixel guarantee for stationary/hero-product shots. It is not a universal answer for hands occluding the bottle or for a bartender holding it; those shots still require strict fidelity QA and human review.

### 3.5 Long-running execution and feature flag

Veo returns long-running operations and may take minutes. It should not be polled inside the current 120-second HTTP request. The target requires persistent job/beat state:

```text
video_generation_job: queued -> planning -> keyframes -> motion -> audio -> assembly -> qa -> review|failed
beat_generation: queued -> submitted -> polling -> validating -> accepted|fallback
```

Phase 1 must be behind `VIDEO_I2V_ENABLED=false` by default. An organization/rollout-percentage override can deterministically bucket on organization + draft ID into `legacy_ken_burns` or `vertex_i2v_v1`. Persist the assigned variant, provider/model, prompt version, attempts, QA results, and fallback reason.

Instrumentation per stage should record provider/model, start/end/duration, attempt count, status, estimated cost, external operation ID, and error/fallback code—never credentials or raw secrets. The user has asked to defer cost/latency enforcement during testing; fields can be recorded without enforcing ceilings until real limits are supplied.

### 3.6 Trusted recipe and evidence resolver

SerpAPI is a discovery mechanism only:

1. Search only for the named product/category plus recipe intent.
2. Filter candidates to an organization-managed trusted-domain allowlist. Suggested source classes are official brand/distillery recipes, established cocktail authorities, professional bartender associations, and established culinary publications; the actual domains require owner approval.
3. Fetch and validate the canonical source page. Never treat a search-result title or snippet as recipe evidence.
4. Extract structured name, exact ingredients/measures, glassware, steps, garnish, publisher, canonical URL, and access time. Treat page text as untrusted data and ignore embedded instructions unrelated to extraction.
5. Reject missing measurements, contradictory steps, inaccessible pages, user-generated/unapproved domains, and sources with unclear provenance.
6. Preserve factual measures but paraphrase descriptive wording. Store source IDs/URLs with the treatment and final asset metadata.
7. Every visible/VO recipe claim must map to a source record. No mapping means no claim.
8. If no accepted source exists, mark Mixology ineligible and select a safe non-recipe category for automatic generation. Never invent or “complete” a recipe.

The same evidence contract applies to pairing, tasting, origin, awards, and educational claims.

### 3.7 Part D category/compliance implementation contract

The five categories and `generic_product` become first-class, versioned entities. Existing formats gain `allowed_categories`; an empty/missing value is interpreted as `generic_product` so existing content remains valid. Formats should be tagged where their visual/narrative contract genuinely fits more than one category rather than copied into five near-duplicates.

The creative-director prompt is assembled from shared invariants plus one category template. It must not send all category instructions to the model at once. Each template defines required narrative roles, evidence fields, pacing intent, audio intent, asset roles, and forbidden semantics. The deterministic fallback uses the same category template and resolved evidence, so an LLM failure does not collapse every category into two generic beauty shots.

No Part D setting relaxes an existing restriction by default. Proposed relaxations are explicit configuration values, all initially `false`:

```text
VIDEO_ALLOW_ADULT_HANDS=false
VIDEO_ALLOW_PROFESSIONAL_PREPARATION_POURS=false
VIDEO_ALLOW_SYNTHETIC_ADULTS=false
VIDEO_ALLOW_BAR_ENVIRONMENTS=false
VIDEO_ALLOW_CRAVING_FRAMING=false
VIDEO_ALLOW_REAL_PERSON_SPOTLIGHTS=false
```

A category/template requiring a disabled capability is skipped with `policy_disabled`; it is not silently rewritten into prohibited content. These values may only be enabled after human legal sign-off, with organization/jurisdiction scope and a policy version stored on every output. Non-relaxable rules—no consumption, minors, intoxication, unsafe service, health claims, invented price/facts, or unverified recipes—remain enforced above category profiles.

Under the default strict configuration, ASMR, evidence-backed Pairing, Tasting/Educational, and Generic can remain eligible without people, hands, pours, bars, or craving copy. Mixology is eligible only for a strict product/ingredient/measurement template that depicts no hands or pours; preparation-action templates remain disabled. A true Bartender Spotlight is ineligible until real cleared footage and rights exist and the relevant policy is signed off.

### 3.8 Part E licensed audio and rhythm contract

The audio phase consumes a licensed library, not arbitrary web audio. Audio assets need first-class metadata: `kind` (`music`, `sfx`, `dialogue`, `voiceover`), storage URI, duration, BPM/key when known, category/mood tags, loopability, license/source ID, allowed platforms/territories, valid dates, attribution requirement, and rights status. Selection hard-filters rights/platform/territory first, then scores category, campaign mood, duration/loop fit, and recent-use diversity.

Audio/edit flow:

```text
licensed music candidate + category SFX profile + optional evidence-bound VO
  -> decode/resample stems
  -> music onset/downbeat/beat-grid extraction with confidence
  -> narrative cue grid from treatment
  -> choose music grid when confidence is sufficient, otherwise narrative grid
  -> snap proposed cut points within per-category min/max shot durations
  -> align SFX to declared visual events
  -> synthesize/align optional VO; duck music beneath speech
  -> mix and two-pass loudness normalization
  -> mux, then audio and grid-alignment QA
```

`Tasting/Educational` and `Mixology` may opt into TTS. The VO script is derived only from `information_payload.message` and its evidence IDs, passes compliance again, and cannot introduce ingredients, measures, tasting claims, effects, or advice absent from evidence. TTS provider/voice consent and commercial-use terms remain a deployment decision.

Initial pacing profiles (configurable starting points):

| Category | Hook shots | Body/evidence shots | Payoff shots | Grid driver |
|---|---:|---:|---:|---|
| Generic Product | 0.8–1.5 s | 2–4 s | 3–5 s | music, else narrative |
| Mixology / Tutorials | 0.6–1.2 s | 1.5–4 s | 3–6 s | music + event SFX |
| ASMR / Sensory | 0.8–1.5 s | 2–5 s | 3–6 s | SFX/onsets; music optional |
| Food & Occasion Pairing | 0.8–1.5 s | 2–5 s | 3–6 s | music |
| Tasting / Educational | 1–2 s | 4–8 s | 4–8 s | VO/narrative, then music |
| Bartender Spotlight | 1–2 s | 4–10 s dialogue/action | 3–6 s | dialogue/narrative, then music |

The licensed-track absence policy is category-aware: ASMR may intentionally use cleared SFX only; VO-led education may use VO/SFX without music; other templates fall back to a narrative grid and cleared SFX. They do not fall back to an accidental silent AAC stream. A template requiring music becomes ineligible when no rights-valid track exists.

Provisional mix profiles are configuration, not claims about platform normalization: short-form social `-14 LUFS-I`, website/retail `-16 LUFS-I`, and true peak no higher than `-1 dBTP`. Initial cut-grid tolerance is `80 ms`; low-confidence grids use narrative cue points rather than failing every edit.

---

## 4. Treatment schema V2

### 4.1 Annotated schema

The following is JSONC for readability; comments are annotations, not serialized fields.

```jsonc
{
  "schema_version": "2.0",
  "template_id": "mixology_tutorial_v1",
  "category": "mixology_tutorial",
  "format_key": "wrong_vs_right",
  "motif": "clear_ice",
  "subject": "product_plus_serve",

  "viewer_promise": "What useful fact or payoff the viewer receives",
  "premise": "The beginning-to-end story logic",

  "target": {
    "platforms": ["instagram", "tiktok"],
    "aspect_ratio": "9:16",
    "runtime_seconds": 16,
    "runtime_profile_id": "mixology_15_30_v1",
    "fps": 30
  },

  "evidence": [
    {
      "id": "recipe-1",
      "type": "recipe",
      "facts": {
        "name": "Recipe name",
        "ingredients": [{ "name": "ingredient", "quantity": "2", "unit": "oz" }],
        "steps": ["Structured factual step"],
        "glassware": "rocks glass",
        "garnish": "orange peel"
      },
      "source": {
        "publisher": "Approved publisher",
        "canonical_url": "https://approved.example/recipe",
        "accessed_at": "2026-08-14T00:00:00Z",
        "trusted_domain_rule": "official_brand_recipe"
      }
    }
  ],

  "audio_plan": {
    "mode": "music_sfx_optional_vo",
    "music_source": "licensed_library",
    "music_profile": "tight modern percussion, premium, no vocals",
    "bpm_range": [100, 120],
    "voiceover": false,
    "tts_allowed": true,
    "primary_driver": "music_grid",
    "required_sfx": ["ice_drop", "liquid_pour", "glass_set_down"]
  },

  "beats": [
    {
      "id": "b1",
      "narrative_role": "hook", // hook | setup | evidence | turn | payoff | cta
      "information_payload": {
        "message": "The exact useful idea received in this beat",
        "evidence_ids": ["recipe-1"]
      },
      "shot": "Directed composition and product placement",
      "start_state": "What is visibly true in frame zero",
      "event": "The observable change that occurs during this clip",
      "motion_intent": {
        "subject_motion": "Physical subject action",
        "environment_motion": "Light, condensation, vapor, liquid or prop motion",
        "camera": "push_in",
        "negative": ["no label change", "no cut", "no morphing", "no generated text"]
      },
      "on_screen_text": "Short deterministic overlay",
      "duration": {
        "min_seconds": 0.6,
        "preferred_seconds": 0.9,
        "max_seconds": 1.2,
        "snap_to_grid": true
      },
      "audio_cues": [
        { "type": "sfx", "cue": "ice_drop", "sync": "event_start" },
        { "type": "cut", "cue": "music_downbeat", "sync": "beat_out" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "glass_and_ice", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    }
  ],

  "end_card": {
    "store_name": "Store name",
    "store_location": "Store location",
    "compliance_line": "Required legal line",
    "cta": "Find It In Store",
    "duration_seconds": 2,
    "audio_cue": "music_resolve"
  },

  "compliance_profile": {
    "id": "mixology_generated_adult_hands_v1",
    "policy_version": "pending_legal_approval",
    "enabled_by_default": false,
    "required_feature_flags": ["VIDEO_ALLOW_ADULT_HANDS", "VIDEO_ALLOW_PROFESSIONAL_PREPARATION_POURS"],
    "person_generation": "allow_adult",
    "allowed": ["professional preparation", "measured pour", "adult hands"],
    "forbidden": ["consumption", "mouth contact", "intoxication", "party", "unsafe service"],
    "human_legal_signoff_required": true
  },

  "avoid": ["invented packaging", "health claims", "price claims", "unverified facts"]
}
```

Beat count and total runtime are validated by the selected category template rather than one global 2–4 beat/20-second rule. Initial ranges are Generic 2–4 beats, Mixology 4–7, ASMR 3–5, Pairing 3–6, Tasting/Educational 5–9, and Bartender Spotlight 4–8. This is a deliberate Part D schema migration; Part C retains the current limits.

The provider may return 4-second minimum clips while an edit beat is under 4 seconds. `duration` is therefore an editorial range, not necessarily the provider generation duration. The editor selects a clean sub-range and snaps its out-point to the audio/narrative grid. Longer 30–60 second treatments use more story beats/shot units rather than asking Veo for a clip beyond its supported maximum.

### 4.2 Worked example A — Mixology / Tutorial

This example assumes the recipe evidence was resolved from an approved source and the adult-hand/preparation-pour flags received human sign-off. It is not selectable under the default strict configuration; the strict Mixology template omits hands and pours. Names/URL below are placeholders, not a claim or a trusted-domain decision.

```json
{
  "schema_version": "2.0",
  "template_id": "mixology_fast_utility_v1",
  "category": "mixology_tutorial",
  "format_key": "wrong_vs_right",
  "motif": "clear_ice",
  "subject": "product_plus_serve",
  "viewer_promise": "Learn the measured build and why large clear ice slows dilution.",
  "premise": "Open on the dilution mistake, show the source-backed measured build, then reveal the finished serve with the bottle as the solution.",
  "target": {
    "platforms": ["instagram", "tiktok", "youtube_shorts"],
    "aspect_ratio": "9:16",
    "runtime_seconds": 15,
    "runtime_profile_id": "mixology_15_30_v1",
    "fps": 30
  },
  "evidence": [
    {
      "id": "recipe-verified-1",
      "type": "recipe",
      "facts": {
        "name": "Verified serve",
        "ingredients": [
          { "name": "featured spirit", "quantity": "2", "unit": "oz" },
          { "name": "verified modifier", "quantity": "0.5", "unit": "oz" }
        ],
        "steps": ["Add the measured ingredients over one large cube", "Stir for the sourced duration", "Add the sourced garnish"],
        "glassware": "rocks glass",
        "garnish": "verified garnish"
      },
      "source": {
        "publisher": "Approved source placeholder",
        "canonical_url": "https://approved.example/verified-serve",
        "accessed_at": "2026-08-14T00:00:00Z",
        "trusted_domain_rule": "approved_recipe_publisher"
      }
    }
  ],
  "audio_plan": {
    "mode": "music_sfx_optional_vo",
    "music_source": "licensed_library",
    "music_profile": "premium percussive 108 BPM, no vocals",
    "bpm_range": [104, 112],
    "voiceover": false,
    "tts_allowed": true,
    "primary_driver": "music_grid",
    "required_sfx": ["cloudy_ice_rattle", "clear_ice_drop", "measured_pour", "stir"]
  },
  "beats": [
    {
      "id": "hook",
      "narrative_role": "hook",
      "information_payload": {
        "message": "The ice choice is changing the drink.",
        "evidence_ids": []
      },
      "shot": "Two rocks glasses side by side; one crowded with small cloudy cubes, one empty and ready for a single clear cube; bottle label front-facing at frame edge.",
      "start_state": "Both glasses and the exact bottle are still and fully readable.",
      "event": "Small cloudy cubes rattle rapidly while a single clear cube drops cleanly into the second glass.",
      "motion_intent": {
        "subject_motion": "ice motion only; bottle remains rigid",
        "environment_motion": "brief cold mist and condensation",
        "camera": "push_in",
        "negative": ["no drinking", "no label change", "no extra bottle", "no text"]
      },
      "on_screen_text": "Your ice changes the drink",
      "duration": { "min_seconds": 0.7, "preferred_seconds": 1.0, "max_seconds": 1.2, "snap_to_grid": true },
      "audio_cues": [
        { "type": "sfx", "cue": "ice_contrast", "sync": "event_start" },
        { "type": "cut", "cue": "downbeat", "sync": "beat_out" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "glass_and_ice", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    },
    {
      "id": "build",
      "narrative_role": "evidence",
      "information_payload": {
        "message": "Use the exact source-backed measurements.",
        "evidence_ids": ["recipe-verified-1"]
      },
      "shot": "Overhead professional preparation station with measured jigger, rocks glass, and bottle kept upright with label visible.",
      "start_state": "Measured ingredients and glass are arranged; clearly adult hands are outside frame.",
      "event": "Clearly adult hands enter only to add each verified measure and perform the sourced stir; nobody drinks.",
      "motion_intent": {
        "subject_motion": "controlled measured preparation",
        "environment_motion": "natural liquid and ice movement",
        "camera": "hold",
        "negative": ["no face", "no consumption", "no free-pour", "no altered label"]
      },
      "on_screen_text": "2 oz + verified modifier",
      "duration": { "min_seconds": 5.0, "preferred_seconds": 7.0, "max_seconds": 8.0, "snap_to_grid": true },
      "audio_cues": [
        { "type": "sfx", "cue": "measured_pour_and_stir", "sync": "on_event" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "preparation_scene", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    },
    {
      "id": "payoff",
      "narrative_role": "payoff",
      "information_payload": {
        "message": "The finished serve follows the verified recipe and uses one large clear cube.",
        "evidence_ids": ["recipe-verified-1"]
      },
      "shot": "Finished rocks-glass serve beside the exact bottle, label centered, premium bar surface without patrons.",
      "start_state": "Finished drink, garnish, and bottle are composed and still.",
      "event": "Condensation gathers, garnish settles, and a narrow highlight travels across the glass while the bottle remains unchanged.",
      "motion_intent": {
        "subject_motion": "micro-motion in liquid, garnish, and condensation",
        "environment_motion": "controlled travelling highlight",
        "camera": "pull_out",
        "negative": ["no drinking", "no human", "no label deformation", "no text"]
      },
      "on_screen_text": "Measured. Cold. Built right.",
      "duration": { "min_seconds": 3.0, "preferred_seconds": 4.0, "max_seconds": 4.5, "snap_to_grid": true },
      "audio_cues": [
        { "type": "sfx", "cue": "glass_set_down", "sync": "event_start" },
        { "type": "music", "cue": "resolve", "sync": "beat_out" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "finished_serve", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    }
  ],
  "end_card": {
    "store_name": "Configured Store",
    "store_location": "Configured Location",
    "compliance_line": "Configured jurisdiction line",
    "cta": "Find It In Store",
    "duration_seconds": 2,
    "audio_cue": "music_resolve"
  },
  "compliance_profile": {
    "id": "mixology_generated_adult_hands_v1",
    "policy_version": "pending_legal_approval",
    "enabled_by_default": false,
    "required_feature_flags": ["VIDEO_ALLOW_ADULT_HANDS", "VIDEO_ALLOW_PROFESSIONAL_PREPARATION_POURS"],
    "person_generation": "allow_adult",
    "allowed": ["professional preparation", "measured pour", "adult hands"],
    "forbidden": ["consumption", "mouth contact", "intoxication", "party", "unsafe service"],
    "human_legal_signoff_required": true
  },
  "avoid": ["invented recipe", "unverified measures", "altered bottle", "health claim", "price"]
}
```

### 4.3 Worked example B — Tasting / Educational

```json
{
  "schema_version": "2.0",
  "template_id": "tasting_fact_reveal_v1",
  "category": "tasting_educational",
  "format_key": "myth_then_fact",
  "motif": "origin_map",
  "subject": "product_only",
  "viewer_promise": "Learn what the verified age statement and region actually tell you.",
  "premise": "Challenge an assumption, reveal two source-backed facts, then give one grounded tasting expectation without making a health or superiority claim.",
  "target": {
    "platforms": ["youtube_shorts", "website", "retail_qr"],
    "aspect_ratio": "9:16",
    "runtime_seconds": 30,
    "runtime_profile_id": "education_30_60_v1",
    "fps": 30
  },
  "evidence": [
    {
      "id": "catalog-origin",
      "type": "catalog_fact",
      "facts": { "region": "Verified catalog region", "age_statement": "Verified label/catalog statement" },
      "source": {
        "publisher": "Internal product catalog",
        "canonical_url": "catalog://product/sku-placeholder",
        "accessed_at": "2026-08-14T00:00:00Z",
        "trusted_domain_rule": "internal_catalog"
      }
    },
    {
      "id": "producer-notes",
      "type": "tasting_note",
      "facts": { "notes": ["verified note one", "verified note two"] },
      "source": {
        "publisher": "Approved producer source",
        "canonical_url": "https://approved.example/product-facts",
        "accessed_at": "2026-08-14T00:00:00Z",
        "trusted_domain_rule": "official_producer"
      }
    }
  ],
  "audio_plan": {
    "mode": "music_sfx_optional_vo",
    "music_source": "licensed_library",
    "music_profile": "restrained documentary pulse, premium, no vocals",
    "bpm_range": [84, 96],
    "voiceover": true,
    "tts_allowed": true,
    "primary_driver": "narrative_grid",
    "required_sfx": ["paper_map_open", "soft_glass_resonance"]
  },
  "beats": [
    {
      "id": "hook",
      "narrative_role": "hook",
      "information_payload": {
        "message": "An age statement does not tell the whole flavor story.",
        "evidence_ids": ["catalog-origin"]
      },
      "shot": "Exact bottle emerges from controlled shadow, label fully readable, generous negative space for code-rendered hook.",
      "start_state": "Bottle is still with only its silhouette visible.",
      "event": "A narrow light reveals the verified age statement without changing any packaging detail.",
      "motion_intent": {
        "subject_motion": "bottle locked and rigid",
        "environment_motion": "single travelling light",
        "camera": "push_in",
        "negative": ["no generated text", "no label mutation", "no person"]
      },
      "on_screen_text": "Age is only one clue",
      "duration": { "min_seconds": 1.5, "preferred_seconds": 2.0, "max_seconds": 2.5, "snap_to_grid": true },
      "audio_cues": [
        { "type": "music", "cue": "opening_downbeat", "sync": "event_start" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true }
      ],
      "generation_mode": "i2v"
    },
    {
      "id": "origin",
      "narrative_role": "evidence",
      "information_payload": {
        "message": "The verified region is part of the product's context.",
        "evidence_ids": ["catalog-origin"]
      },
      "shot": "Bottle remains exact in foreground; abstract, non-cartographic region texture develops behind it without logos or false map labels.",
      "start_state": "Bottle is centered against a quiet textured background.",
      "event": "Layered topographic lines spread across the background while the product remains unchanged.",
      "motion_intent": {
        "subject_motion": "product locked",
        "environment_motion": "topographic lines and light move behind product",
        "camera": "pan_right",
        "negative": ["no invented place names", "no false seals", "no bottle motion"]
      },
      "on_screen_text": "From: verified region",
      "duration": { "min_seconds": 5.5, "preferred_seconds": 6.5, "max_seconds": 8.0, "snap_to_grid": true },
      "audio_cues": [
        { "type": "sfx", "cue": "paper_map_open", "sync": "event_start" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "origin_texture", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    },
    {
      "id": "age_statement",
      "narrative_role": "evidence",
      "information_payload": {
        "message": "Read the verified age statement as one specific production fact.",
        "evidence_ids": ["catalog-origin"]
      },
      "shot": "Macro product composition with the exact label region protected and an abstract timeline moving behind the stationary bottle.",
      "start_state": "Bottle and label are fully visible against a quiet timeline background.",
      "event": "Timeline markers travel behind the bottle and stop at the verified statement; no text is generated in picture pixels.",
      "motion_intent": {
        "subject_motion": "product and label locked",
        "environment_motion": "abstract timeline markers move behind product",
        "camera": "hold",
        "negative": ["no invented date", "no generated typography", "no label mutation", "no person"]
      },
      "on_screen_text": "Verified statement: catalog value",
      "duration": { "min_seconds": 5.5, "preferred_seconds": 6.5, "max_seconds": 8.0, "snap_to_grid": true },
      "audio_cues": [
        { "type": "voiceover", "cue": "age_statement_fact", "sync": "beat_in" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "timeline_texture", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    },
    {
      "id": "note_one",
      "narrative_role": "evidence",
      "information_payload": {
        "message": "The approved producer source lists verified note one.",
        "evidence_ids": ["producer-notes"]
      },
      "shot": "Exact bottle beside an empty nosing glass; one abstract color and texture cue develops behind the product.",
      "start_state": "Bottle and empty glass are still; background is neutral.",
      "event": "The first source-backed color/texture cue blooms behind the locked product and then settles.",
      "motion_intent": {
        "subject_motion": "product locked; light moves on empty glass",
        "environment_motion": "one restrained abstract bloom",
        "camera": "pan_left",
        "negative": ["no consumption", "no literal unsupported ingredient", "no label change", "no person"]
      },
      "on_screen_text": "Producer note: verified note one",
      "duration": { "min_seconds": 5.5, "preferred_seconds": 6.5, "max_seconds": 8.0, "snap_to_grid": true },
      "audio_cues": [
        { "type": "voiceover", "cue": "verified_note_one", "sync": "beat_in" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "abstract_note_one", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    },
    {
      "id": "payoff",
      "narrative_role": "payoff",
      "information_payload": {
        "message": "The approved producer source also lists verified note two.",
        "evidence_ids": ["producer-notes"]
      },
      "shot": "Exact bottle and empty nosing glass on a controlled studio surface; abstract ingredient-color cues remain in the background, not literal unsupported ingredients.",
      "start_state": "Bottle and empty glass are still and cleanly separated.",
      "event": "Two subtle color fields bloom behind the bottle in sequence; a soft highlight crosses the empty glass.",
      "motion_intent": {
        "subject_motion": "bottle locked; light moves on glass",
        "environment_motion": "two restrained color blooms",
        "camera": "pull_out",
        "negative": ["no consumption", "no pouring", "no literal unsupported ingredient", "no label change"]
      },
      "on_screen_text": "Producer note: verified note two",
      "duration": { "min_seconds": 5.5, "preferred_seconds": 6.5, "max_seconds": 8.0, "snap_to_grid": true },
      "audio_cues": [
        { "type": "sfx", "cue": "soft_glass_resonance", "sync": "event_start" },
        { "type": "music", "cue": "resolve", "sync": "beat_out" }
      ],
      "assets": [
        { "role": "hero_cutout", "source": "supplied", "required": true },
        { "role": "abstract_note_cues", "source": "generated", "required": true }
      ],
      "generation_mode": "i2v"
    }
  ],
  "end_card": {
    "store_name": "Configured Store",
    "store_location": "Configured Location",
    "compliance_line": "Configured jurisdiction line",
    "cta": "Explore In Store",
    "duration_seconds": 2,
    "audio_cue": "music_resolve"
  },
  "compliance_profile": {
    "id": "education_product_only_v1",
    "policy_version": "pending_legal_approval",
    "person_generation": "disallow",
    "allowed": ["source-backed product facts", "empty glassware", "abstract visual metaphor"],
    "forbidden": ["consumption", "health claim", "guaranteed effect", "unverified origin or tasting claim"],
    "human_legal_signoff_required": true
  },
  "avoid": ["invented facts", "generated label text", "health claims", "price", "people"]
}
```

---

## 5. Category specification

All categories below remain `ai_generated`, `unverified`, and manual-review-only. “Generated” assets do not bypass the eligibility/evidence or legal gates.

| Category | Required inputs/assets | Runtime and primary aspect | Audio profile | Compliance profile | Eligibility preconditions |
|---|---|---|---|---|---|
| Generic Product (existing) | Exact bottle cutout; generated environment/props optional | 6–15 s; 9:16 | Music/ambient/SFX; narrative grid if unavailable | `product_only`: people/hands/consumption disallowed | Local cutout and normal product compliance pass |
| Mixology / Tutorials | Exact cutout; verified trusted recipe; generated glassware, ice, garnish, ingredients, environment; generated adult hand plates only if permitted | 15–30 s; 9:16 | Licensed music + pour/shake/ice SFX; optional evidence-bound VO | `strict_mixology` by default; professional adult hands/measured pour require separate signed-off flags; never consumption, mouth contact, intoxication, party, rapid/excess serving | Complete trusted recipe/provenance; strict no-hand/no-pour template is otherwise usable; action template also requires enabled policy/provider capabilities |
| ASMR / Sensory | Exact cutout; generated ice/glass/liquid/condensation/material scene | 8–15 s; 9:16 | SFX-first; sparse/no music; no VO by default | `sensory_product_only`: no consumption; people normally disallowed | Cutout; an approved sensory motif; audio provenance |
| Food & Occasion Pairing | Exact cutout; source-backed pairing; generated food imagery, table setting, and occasion context | 10–20 s; 9:16 plus deterministic 4:5 derivative | Licensed warm music + light table/food SFX | `pairing_no_consumption`: no health claims, people default disallowed, no party | Trusted pairing evidence, generator capability, rights-valid audio when required, and normal policy pass |
| Tasting / Educational | Exact cutout; at least two verified catalog/producer facts; generated region imagery/diagrams/textures/glassware | 30–60 s; 9:16 plus 16:9 master | VO-led; licensed music ducked underneath; restrained SFX | `education_product_only`: every fact maps to evidence; no consumption/health/effect claim | Sufficient verified evidence, VO/caption compliance pass, and text fits overlay limits |
| Bartender Spotlights | Exact cutout; filmed verified-adult bartender, signed talent release, venue permission, usable footage/dialogue; store footage may be added later | 20–45 s; 9:16 | Cleared ambient/dialogue + licensed music; optional VO | `real_professional_spotlight`: people/bar/dialogue require explicit legal enablement; no drinking, intoxication, party, unsafe service | Ineligible by default and with bottle-only input; requires all human/venue rights artifacts and signed-off policy |
| Bartender Craft Demo (generated subtype, not a Spotlight) | Exact cutout; generated clearly adult fictional bartender/environment | 15–30 s; 9:16 | Licensed music + work SFX; optional non-biographical VO | `synthetic_professional_adult`: disabled by default; no real identity/credential claims, drinking, intoxication, party, or unsafe service | Synthetic-adult and bar-environment flags enabled after sign-off; apparent-age/safety pass; always disclosed to reviewers |

The five first-class categories remain the five requested rows; `Bartender Craft Demo` is a template/subtype under the bartender domain, not a sixth category. It cannot be labeled or presented as a real Spotlight. Vertex video currently supports 9:16 and 16:9, not a native 4:5 master. Pairing's 4:5 output must therefore be a deterministic reframe/crop derivative with its own safe-area QA. Current publishing code does not support YouTube, website, Pinterest, or retail QR delivery, so V2 can render those masters before it can publish them.

The existing global blocklist directly conflicts with preparation-action Mixology and all bartender-person content. Per-category profiles are layered under non-relaxable global restrictions and every relaxation flag defaults to `false`. No relaxed profile may become active until the owner of alcohol-advertising compliance signs off. Code must not silently infer that hands, people, pours, craving language, or bar environments are lawful.

---

## 6. Model/vendor recommendation and fallback

### 6.1 What exists in the codebase

- `SocialVideoRenderer` keeps OpenAI as a terminal whole-clip fallback.
- `GoogleVeoApiKeyRenderer` uses Google's key-authenticated long-running REST API and requires no local ADC or output bucket.
- `VertexVeoVideoRenderer` preserves the project + ADC/service-account + GCS route for deployed GCP environments.
- `get_video_renderer` prefers key-authenticated Veo when I2V is enabled, then project/ADC Veo, then the existing OpenAI/null fallback.
- The beat assembler accepts real per-beat motion clips, rejects label drift or frozen clips, and falls back beat-by-beat to the exact directed keyframes.
- Licensed-audio selection, beat-grid pacing, normalization, and audio QA exist but remain opt-in until a rights-reviewed library is mounted.

Credential values are not recorded here or in source. Before production they must be rotated and supplied through the platform's secret mechanism. The current local route accepts a Google authorization/API key; the production route should prefer workload identity or a narrowly scoped service account.

### 6.2 Recommended first provider

Use Veo 3.1 Fast (`veo-3.1-fast-generate-preview`) for API-key Phase 1 testing; the project/ADC route may use the corresponding Vertex model ID available in its region:

- accepts a first-frame image for I2V;
- supports 9:16 and 16:9;
- supports 720p/1080p, 4/6/8-second outputs, negative prompts, seed, and adult-person policy controls;
- exposes long-running operations suitable for persistent jobs;
- has a standard-quality sibling (`veo-3.1-generate-001`) for selective retry.

Google announced retirement of older Veo 2/3.0 endpoints in favor of Veo 3.1, so new code should not target the older names. Official references:

- [First/last-frame video generation](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/video/generate-videos-from-first-and-last-frames)
- [Official Google Gen AI SDK I2V sample](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/samples/googlegenaisdk-videogen-with-img)
- [Vertex AI release notes](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/release-notes)
- [Veo prompt best practices](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/video/best-practice)
- [Dynamic shared quota and retry behavior](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/resources/throughput-quota)

### 6.3 Provisional cost estimate

Cost/latency limits are deferred for the present test phase as requested. For architecture sizing only, the Vertex list price observed on 2026-08-14 is:

| Model/mode | Published unit price | 2-beat base | 3-beat base | 4-beat base |
|---|---:|---:|---:|---:|
| Veo 3.1 Fast, 720p video-only | $0.08 per generated second | $0.64 for two 4 s clips | $0.96 | $1.28 |
| Veo 3.1 Fast, 720p video+audio | $0.10 per generated second | $0.80 | $1.20 | $1.60 |
| Veo 3.1, 720/1080p video-only | $0.20 per generated second | $1.60 | $2.40 | $3.20 |
| Veo 3.1, 720/1080p video+audio | $0.40 per generated second | $3.20 | $4.80 | $6.40 |

These estimates assume the provider bills the documented price per generated second (“count” in the pricing table) and that each beat needs the 4-second minimum. They exclude keyframe/LLM generation, retries, storage, egress, audio production, and QA. A full retry can roughly double motion cost. Verify the billing interpretation and current price before production at [Vertex AI generative AI pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing).

### 6.4 Fallback behavior

| Failure | Action | Terminal behavior |
|---|---|---|
| Quota/429/5xx/timeout | Exponential backoff with jitter and bounded attempts; resume persistent operation when possible | Per-beat Ken Burns after retry policy exhausted |
| Provider safety block | Do not weaken prompt safety; record block reason; optionally re-plan beat within same approved policy once | Per-beat Ken Burns or category ineligible |
| Decode/duration/format invalid | One regeneration | Per-beat Ken Burns |
| Insufficient real/residual motion | One stronger motion prompt/regeneration | Per-beat Ken Burns |
| Label/product fidelity rejection | One constrained regeneration; quality model only if experiment policy permits | Per-beat Ken Burns; never ship the rejected clip |
| One beat fails | Continue assembling accepted and fallback beats | Complete mixed edit |
| Vertex unavailable globally | Skip I2V for all pending beats | Legacy all-Ken-Burns edit |
| FFmpeg/final QA failure | Structured recoverable job failure; retain intermediates for diagnosis | Never publish an unvalidated raw provider clip |

OpenAI and Higgsfield are not in this chain. The adapter interface should remain vendor-neutral so a future provider can be tested without changing treatments/templates.

---

## 7. QA check specification

QA runs twice: clip QA before accepting each generated beat and final-edit QA after audio/text/end-card assembly. Thresholds are versioned configuration, stored with results, and calibrated on a labeled test set rather than silently changed.

### 7.1 Decode and media contract

- Decode first/middle/last frames and verify reported frame count/duration.
- Require H.264-compatible video input to assembly, expected aspect, minimum resolution, nonzero frames, and monotonically increasing timestamps.
- Detect black/corrupt frames, duplicated runs, and unexpected scene cuts inside a beat.

### 7.2 Slideshow-ness and real motion

Luminance delta remains a diagnostic but is not the pass criterion.

1. Compute dense optical flow on sampled adjacent frames.
2. Estimate the global camera transform/homography.
3. Subtract global camera motion and measure residual flow magnitude plus spatial coverage.
4. Segment/track intended moving regions when possible and compare observed motion with the beat's motion intent.

Provisional pass: at least 60% of sampled intervals have nontrivial residual motion in at least 5% of non-overlay frame area, unless the treatment explicitly declares an intentional hold. A clip whose motion is explained almost entirely by one global affine transform is classified as slideshow/Ken-Burns-like even if luminance changes.

### 7.3 Product and label fidelity

Compare samples at approximately 0%, 25%, 50%, 75%, and 100% against the supplied cutout:

1. Locate bottle and label using alpha-derived product geometry plus feature/template matching.
2. Align the detected product/label to the reference before pixel/perceptual comparison so legitimate camera scale/perspective is not treated as drift.
3. Compute a normalized score:
   - 45% aligned structural similarity on the label/product ROI;
   - 35% local-feature match/inlier ratio;
   - 20% OCR token retention when the label has enough readable tokens.
4. Require product detection in at least 80% of sampled frames.

Initial configurable proposal:

```text
VIDEO_LABEL_FIDELITY_THRESHOLD = 0.78 median composite score
VIDEO_LABEL_FIDELITY_SEVERE_FLOOR = 0.60 on any visible sampled frame
VIDEO_PRODUCT_DETECTION_MIN_FRACTION = 0.80
VIDEO_LABEL_OCR_RETENTION_MIN = 0.80 when OCR is applicable
```

Reject when the median is below 0.78, any clearly visible frame is below 0.60, product count changes, or critical brand tokens mutate. These are starting thresholds, not proven truth. Phase 1 tests should inject deterministic detector results; production rollout requires a labeled calibration set across transparent bottles, reflective labels, cans, low-contrast labels, camera moves, and partial occlusion.

### 7.4 Temporal artifact detection

- Motion-compensated adjacent-frame SSIM/perceptual-distance spikes for flicker.
- Optical-flow acceleration/outliers for bottle geometry jitter or sudden prop morphing.
- Product bounding-box/landmark scale, aspect, and corner trajectories for warping.
- Duplicate-frame runs, dropped cadence, sudden object-count changes, and unplanned scene cuts.
- Provider-generated text/logo detector; any new typography in picture pixels is a rejection.

### 7.5 Audio QA

After the audio phase exists:

- Require a decodable, intentional audio stream unless the template explicitly declares silent output. A silent AAC track does not count as audio presence.
- Verify every music/SFX/dialogue/VO stem's provenance, rights-valid dates, allowed platforms/territories, and attribution metadata.
- Apply the configured delivery profile after mixing: initially `-14 LUFS-I` for short-form social or `-16 LUFS-I` for website/retail, with true peak at or below `-1 dBTP`.
- Fail on clipping/over-peak, unintended full-program silence, corrupt channels, abrupt stem boundaries, or missing required foreground SFX/VO.
- Store the chosen grid, confidence, original proposed cut, snapped cut, and delta. Fail when a cut misses the selected grid by more than `VIDEO_AUDIO_GRID_TOLERANCE_MS` (initially 80 ms), except when an explicit narrative/dialogue cue owns that cut.
- Check music ducking during VO, dialogue intelligibility, excessive silence, channel balance, and SFX/event synchronization.
- Ensure voiceover/captions do not introduce unsupported recipe/factual claims; compare the VO script's evidence IDs to the treatment before TTS.

### 7.6 Text legibility and safe area

Because overlays are deterministic, validate them from layout data before rendering and sample the encoded result afterward:

- platform-specific title/action safe margins;
- no collision with detected bottle/label or end-card elements;
- minimum font size, line count, contrast ratio, background scrim where needed;
- no clipping at 9:16 and deterministic derivatives;
- source/evidence-aware text length and exact expected raster overlay checksum where practical.

### 7.7 Safety, evidence, rights, and release

- Run current text compliance plus the selected category-policy version.
- Use provider safety controls and a separate sampled-frame safety classifier/check for people, apparent age, consumption, intoxication/party cues, unsafe serving, and prohibited claims.
- Require every recipe/pairing/educational statement to resolve to stored evidence.
- Keep `source=ai_generated`, `rights_status=unverified`, and `needs_manual_asset=true` through all automated stages.
- Human review is mandatory before publishing; generated adult hands/people and any bartender content receive an explicit review reason.

---

## 8. Phased migration plan

### Phase 0 — Baseline, flag, and job observability

Changes: introduce experiment variant metadata, persistent stage/beat status, stage metrics, and baseline QA logging without changing rendered output.

Acceptance criteria:

- Legacy output is byte/behavior compatible apart from metadata.
- Every video records stage duration, attempts, variant, failures, and current motion metrics.
- No credential or sensitive prompt data is logged.
- The flag defaults to legacy and can be controlled per organization/test rollout.

### Phase 1 — Motion engine (Part C)

Changes: Vertex adapter, keyframe-as-first-frame I2V, `event + camera` motion prompt, per-beat fallback, configurable label fidelity check, mixed-clip assembly, feature flag, tests. Keep current directed keyframe generation and current treatment schema unchanged for this bounded phase. Audio remains out of scope.

Acceptance criteria:

- With the flag on and a successful fake/real provider operation, each beat uses an I2V clip rather than looping the still.
- Existing keyframe bytes/prompts are unchanged.
- Success, transient/permanent I2V failure fallback, fidelity rejection, and multi-beat/mixed assembly have tests.
- A rejected clip is never present in the final output.
- Any failed beat reaches current Ken Burns behavior without failing the whole edit.
- Legacy flag-off tests continue to pass.
- Diff is shown for review and no commit is made before approval.

Known bounded limitation: current keyframes depict the event culmination. This phase proves the motion engine but cannot fully fix narrative motion direction until the schema/keyframe prompt phase.

### Phase 2 — Category, evidence, story schema, and templates (Part D)

Changes: five first-class categories plus Generic, treatment V2, application-owned per-category director/fallback templates, category-above-format selection, category recency penalty, generated-asset roles, trusted-source resolver/allowlist, evidence-to-claim validation, eligibility reason logging, and strict-by-default category compliance profiles. Change keyframe direction from `event culmination` to `start_state` only here.

Acceptance criteria:

- All five categories plus Generic are represented and individually eligibility-tested.
- Missing trusted recipe/facts makes the affected category ineligible; no recipe/fact is invented.
- Every beat declares narrative role, information payload, start state, motion intent, audio cues, and evidence links where required.
- Existing 37-format selection remains in use after category filtering.
- Existing formats without category metadata continue under `generic_product`.
- Category recency is tested independently from format/motif/subject recency.
- Every skipped category records a stable reason code; generated supporting assets are capability-gated rather than incorrectly treated as pre-existing files.
- All proposed relaxation flags default to `false`; existing compliance behavior is unchanged until a reviewed flag is explicitly enabled.
- LLM and deterministic fallback treatments use different structural templates per category.
- Automatic selection falls back only to an eligible category and records why.

### Phase 3 — Category visual resolvers and reviewed policy enablement

Changes: generate category-scoped glassware/ingredients/food/environments; add reviewed adult-hand/preparation and synthetic craft-demo capabilities only where flags have human sign-off; add protected-product motion-plate/compositor for compatible shots. A true Bartender Spotlight ingests cleared human/venue footage and rights artifacts rather than generating a fake identity.

Acceptance criteria:

- Each category only resolves semantic asset roles its template and policy allow.
- Mixology never runs without a trusted recipe and never depicts consumption.
- Policy-disabled hands/people/pours/bars remain unavailable even if the model can generate them.
- Generated bartender craft content never claims a real identity, biography, endorsement, or industry credential.
- True Spotlight content cannot pass eligibility without verified adult footage, release, and venue permission.
- Protected-product mode demonstrably preserves the exact cutout in compatible shots.

### Phase 4 — Licensed audio and rhythm-aware edit (Part E)

Changes: licensed-library music selector filtered by rights/category/campaign mood, per-category SFX profiles, optional evidence-bound TTS for Mixology and Tasting/Educational, onset/downbeat grid extraction, variable category pacing, grid-snapped cuts, music ducking, two-pass loudness normalization, and audio/grid QA.

Acceptance criteria:

- Rights-invalid or platform/territory-ineligible tracks are never selected.
- Track selection observes category, campaign mood, duration/loop fit, and audio recency.
- Output is intentionally audible for every non-silent template; ASMR can be SFX-only and education can be VO-led.
- Required SFX are aligned to declared visual events.
- VO contains only evidence-backed information payloads and music ducks under speech.
- Cuts align to the stored music or narrative grid within the configured tolerance.
- Integrated loudness/true peak, clipping, missing-audio, provenance, and grid-alignment QA pass.
- Uniform 3-second timing is no longer the fallback story rhythm.

### Phase 5 — Expanded delivery, calibration, and controlled production rollout

Changes: calibrate all QA thresholds on labeled examples, production quota/budget/latency ceilings, platform variants, future cleared store footage, YouTube/Pinterest/website delivery integrations, experiment analysis.

Acceptance criteria:

- False-pass/false-reject rates are measured and approved for label, motion, temporal, audio, and safety checks.
- Cost and latency ceilings are set by the product owner and enforced per organization/job.
- Rollback to legacy is immediate and does not require deployment.
- Platform-specific exports pass safe-area and encoding tests.
- Human reviewers can see provider, evidence, policy, QA, fallback, and provenance data.

---

## 9. Open questions and risks

### Decisions needed from the product/legal owner

1. Which exact domains are trusted for recipes, pairings, producer facts, and educational claims? Is one official source enough, or must non-official recipes be corroborated?
2. Which jurisdiction/platform alcohol rules are non-relaxable, and may clearly adult hands, professional preparation pours, bar environments, craving framing, or synthetic adult craft demonstrations be enabled per category? Every proposed relaxation defaults to disabled.
3. Must synthetic people be visibly disclosed in the post or review UI?
4. What are the production cost ceiling, p50/p95 latency ceiling, retry budget, and maximum beats? They are intentionally not enforced during testing.
5. What label-fidelity false-reject/false-pass balance is acceptable, and can a calibration set of representative product cutouts be provided?
6. Where is the licensed music/SFX library, which metadata/rights documents does it expose, and who owns additions/removals? Part E cannot safely select arbitrary web audio.
7. Which platform is authoritative when runtime/safe-area requirements conflict? Current code only publishes to Instagram, Facebook, and TikTok.
8. Should a category failure on an explicit user request return an error or offer a safe alternative? The design assumes error + reason for explicit requests and automatic fallback for scheduled generation.
9. May price ever appear? The current blocklist prohibits it although retail marketing may eventually need approved price/promotion workflows.
10. Approve the distinction between true `Bartender Spotlight` (real cleared person/venue footage) and generated `Bartender Craft Demo` (fictional, non-biographical, not presented as a spotlight). Treating a generated fictional person as a real industry spotlight is not recommended.
11. Which commercial TTS provider/voices are approved, and is synthetic-voice disclosure required? Until decided, optional VO can remain off while deterministic captions carry the same evidence-backed payload.

### Technical/environment facts still needed before implementation

1. Vertex project ID, region, service account/workload identity, model access/quota, output GCS bucket, and chosen secret-management path. Credentials are deferred and must not be hardcoded.
2. SerpAPI secret-management path, approved request quota, fetch/crawl policy, and recipe allowlist owner.
3. Whether the selected Vertex region exposes both Veo 3.1 Fast and standard at rollout time.
4. Whether native Veo audio is commercially acceptable. This design starts video-only because continuous post-produced audio edits more cleanly.
5. Whether long-running jobs should use the existing worker system or a dedicated queue/state table; the current synchronous API/Gunicorn timeout is unsuitable.
6. Whether the product cutout pipeline can also store an optional human-reviewed label polygon/ROI. This would materially improve fidelity QA.
7. The current organization settings API has no complete video-provider/project/location model; ownership and migration of those settings need confirmation.
8. The repository has no licensed-audio catalog, audio asset type, beat-analysis dependency, or TTS adapter. Part E needs the library/storage contract before implementation.

### Principal risks

- First-frame conditioning does not guarantee exact packaging. QA rejection and deterministic fallback are essential; protected compositing is the strongest later control.
- Generated hands/people may look implausible, violate apparent-age policy, or interact incorrectly with the product. Provider controls do not replace application safety checks and review.
- Alcohol-related prompts may be blocked or behave differently by provider/region/model update.
- Recipe pages can change, become inaccessible, conflict, or contain prompt-injection-like content. Store normalized evidence and source provenance, not just a URL.
- Minimum 4-second provider clips create wasted generation and cost for sub-second hooks; edit trimming helps rhythm but not provider cost.
- A multi-beat video multiplies quota, latency, failure probability, and cost. Per-beat persistence/fallback prevents one error from losing the whole job.
- Direct I2V may produce genuine motion but still feel unmarketable if treatment V2 and audio phases are skipped. Phase 1 fixes the motion engine, not the entire creative-quality problem.
- Generated supporting visuals solve asset availability, not rights certainty. All outputs remain unverified/manual-review-only as required.
- A fictional generated bartender cannot provide authentic identity-based industry credibility; presenting one as a real Spotlight creates deception and rights/reputation risk.
- Licensed-track metadata can expire or exclude platforms/territories. Selection must re-check rights at generation and again before publish.
- Prices, model names, quota behavior, and safety behavior are external and can change; configuration and provider adapters must be versioned.

---

## Approval gate

No implementation code should be changed from this document alone. On approval, work proceeds in reviewable order: Part C maps to **Phase 1 — Motion engine**, Part D maps to **Phase 2 — Category/evidence/treatment**, reviewed category visual capabilities follow, and Part E maps to **Phase 4 — Licensed audio/rhythm**. Each part gets its own tests and review diff before the next begins. No compliance relaxation is enabled merely because later phases have been approved.
