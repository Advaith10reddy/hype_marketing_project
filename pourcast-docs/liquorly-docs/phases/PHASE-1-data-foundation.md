# Phase 1 — Data Foundation

> **Prereq reading:** all context files, especially `02-DATA-MODEL.md` (Phase 1 tables) and `04-EXTERNAL-INTEGRATIONS.md` (POS, events, holidays).
> **Depends on:** Phase 0.
> **Goal:** get all the raw material into the system — inventory, sales, product catalog, day-of-week themes, holidays, local events, and the media asset library — so the decision engine (Phase 2) has data to work with.

## Objective

Build the ingestion and catalog layer. After this phase, the system knows the store's products, current stock, recent sales, the theme for each weekday, upcoming relevant holidays and local events, and which images/videos are available (and cleared) for each product. No content is generated yet.

## Deliverables

1. Product catalog CRUD + list/search.
2. CSV ingestion for inventory and sales (the first, POS-agnostic path), with an ingestion-run audit.
3. `PosAdapter` interface (CSV adapter implemented; concrete POS adapters stubbed for later).
4. Themes (day-of-week map) seeded and editable.
5. Holidays seeded (US + drinking-adjacent).
6. Local events integration (SerpApi Google Events) with a 48-hour refresh and hard safety gate.
7. Media asset library: upload to CDN, record source + rights status, associate with products.
8. Internal dashboard screens to view/manage all of the above.

## Tasks

### Catalog (`modules/catalog`)
1. `products` model + CRUD service + endpoints. Include computed `margin` (price − cost, and margin %).
2. Product list with filters (category, brand, active, stock band, sales band) and search.
3. Bulk product import via CSV (name, sku, category, brand, cost, price, abv, size, attributes).

### Ingestion (`modules/ingestion`)
4. `PosAdapter` interface: `fetch_inventory()`, `fetch_sales(range)`.
5. **CSV adapter**: parse uploaded inventory CSV → `inventory_snapshots`; sales CSV → `sales_records`. Validate/normalize; collect row-level errors.
6. Each run writes an `ingestion_runs` row (status, rows processed/failed, idempotency key). Re-uploading the same file is idempotent.
7. Endpoint to upload a CSV + endpoint to view ingestion history and errors.
8. Stub adapters (`LightspeedAdapter`, `SquareAdapter`, …) implementing the interface, raising `NotImplemented` with a clear TODO — so wiring a real POS later is a drop-in.
9. Derived helpers: latest stock per product, sales velocity (units/period), fast/slow-mover classification. Expose as service functions the decision engine will reuse.

### Calendars (`modules/calendars`)
10. **Themes:** seed the day-of-week map from `00-PROJECT-OVERVIEW.md`; CRUD so the client can edit labels, focus category, default post/engagement type.
11. **Holidays:** seed US federal + drinking-adjacent holidays with `relevance` mappings; endpoint to list upcoming holidays in a window.
12. **Local events:** `EventsAdapter` (SerpApi Google Events) scoped to Westford; normalize only
    safety-approved, alcohol-relevant events into `local_events`; use a daily scheduler trigger with a
    48-hour success gate; dedupe occurrences by a stable fingerprint.

### Assets (`modules/assets`)
13. Upload flow: accept an image/video → store to GCS bucket → generate CDN URL + thumbnail → create `assets` row with `source` and `rights_status`.
14. Enforce the rule: only `rights_status='cleared'` assets are publishable (validation helper used later by Phase 3/4). `scraped`/`unverified` are internal-only.
15. Associate assets with products; allow generic/lifestyle assets (no product).
16. Optional: a "needs image" view listing products that have no cleared asset.
17. (Optional, low priority) a bulk import path for the pre-scraped images you already have — imported as `source='scraped'`, `rights_status='unverified'` (reference only, never auto-published).

### Internal dashboard screens
18. Products table (view/edit, stock + sales columns, margin).
19. Ingestion page (upload CSV, view run history + errors).
20. Themes editor (weekday → theme).
21. Calendar view of upcoming holidays + local events.
22. Asset library (grid, filter by product/source/rights, upload, set rights status).

## API endpoints (this phase)
- `GET/POST/PATCH /products`, `POST /products/import-csv`
- `POST /ingestion/inventory`, `POST /ingestion/sales`, `GET /ingestion/runs`
- `GET/PATCH /themes`
- `GET /holidays`, `POST /holidays/seed`
- `GET /events`, `POST /events/refresh`
- `GET/POST /assets`, `PATCH /assets/{id}` (rights status), `POST /assets/upload`

## Env vars introduced
- `EVENTS_PROVIDER=serpapi`, `SERPAPI_API_KEY`, `EVENTS_REFRESH_HOURS`,
  `EVENTS_SEARCH_LOCATION`, and `EVENTS_TIMEZONE`.
- Confirms `MEDIA_BUCKET`, CDN base URL from Phase 0.

## Acceptance criteria
- [ ] Uploading a sample inventory CSV creates `inventory_snapshots` and an `ingestion_runs` row; re-uploading the same file does not duplicate data.
- [ ] Uploading a sample sales CSV creates `sales_records`; velocity/fast-slow helpers return sane values.
- [ ] Product list filters and search work and show margin, latest stock, recent sales.
- [ ] Themes are seeded and editable; changes persist per org.
- [ ] Upcoming holidays and local events are queryable for the org's city; the daily events refresh job runs and dedupes.
- [ ] An image can be uploaded, lands in the CDN bucket, gets an `assets` row with a working public URL and a rights status.
- [ ] The publishable-asset helper correctly rejects `unverified`/`scraped` assets and accepts `cleared` ones.
- [ ] All internal dashboard screens render real data for the demo org.

## Out of scope
- Any scoring/selection logic (Phase 2), content generation (Phase 2), publishing (Phase 4).

## Gotchas
- Keep ingestion **idempotent** and **auditable** — the client's data quality will be messy; surface row-level errors rather than failing silently.
- `inventory_snapshots` is append-only (a history), not a mutable "current stock" column — trends matter to the decision engine.
- Store enough on `products.attributes` (tasting notes, awards, pairings) for the LLM to write good captions later.
- CDN URLs must be **publicly reachable** — Meta/TikTok will pull from them in Phase 4; verify now.
