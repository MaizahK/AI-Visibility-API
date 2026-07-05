# AI Visibility Intelligence API

A Flask REST API that runs a 3-agent AI pipeline to discover the questions
buyers ask AI assistants in a business's competitive space, simulate whether
the business is visible in the answers, and generate content recommendations
to close the gaps.

## Setup (< 5 minutes)

```bash
cd ai-visibility-api
python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash; use .venv\Scripts\activate.bat on cmd.exe
pip install -r requirements.txt

cp .env.example .env
# Optionally add ANTHROPIC_API_KEY to .env for real LLM calls -- see "Mock mode" below.

flask db upgrade   # creates the SQLite dev.db with the current schema
python run.py      # serves on http://localhost:5000
```

Or with Docker:

```bash
cp .env.example .env
docker compose up --build
```

Smoke test:

```bash
curl http://localhost:5000/health
curl -X POST http://localhost:5000/api/v1/profiles -H "Content-Type: application/json" -d '{
  "name": "Frase", "domain": "frase.io", "industry": "SEO Content Tools",
  "description": "AI-powered content briefs", "competitors": ["surferseo.com", "clearscope.io"]
}'
```

## AI provider: Anthropic (Claude)

This project uses **Anthropic** exclusively, with different models per agent based on
the reasoning each step actually requires:

| Agent | Model | Why |
| :-- | :-- | :-- |
| Agent 1 -- Query Discovery | `claude-haiku-4-5` | Bulk generation of 10-20 short questions is a high-volume, low-ambiguity task. Haiku is fast and cheap, and quality differences vs a larger model are negligible for this kind of list generation. |
| Agent 2 -- Visibility Scoring | `claude-sonnet-5` | This is a judgement call (would this domain plausibly be cited for this exact question, and at what rank) that benefits from stronger reasoning. It also runs once per query (up to 15x per pipeline run), so the cost-per-call needs to stay reasonable -- Sonnet is the right middle ground versus Opus. |
| Agent 3 -- Content Recommendations | `claude-sonnet-5` | Recommendation quality (specific titles, defensible rationale, correct keyword targeting) has the most direct product value of the three agents, so it gets the stronger model despite running only once per pipeline run. |

All three models are overridable via `DISCOVERY_MODEL` / `SCORING_MODEL` / `RECOMMENDATION_MODEL`
env vars without touching code.

### Structured output via forced tool calls

Rather than asking the model to "return JSON" in prose (which is exactly the vague-prompt
failure mode the assessment calls out), every agent gives Claude **exactly one tool** whose
`input_schema` is the JSON shape we want, and forces `tool_choice` to that tool. The
provider validates the tool call arguments against the schema before we ever see them, which
makes malformed JSON dramatically rarer than a "please respond in JSON" system prompt. See
`app/agents/base.py::BaseAgent.call_llm`.

Every agent still treats the LLM as untrusted input: `call_llm` raises `AgentError` on any
failure (network error, missing tool_use block, non-dict payload), and each agent's
`_validate` method drops malformed items, filters unknown enum values to safe defaults, and
raises if nothing usable survives. Callers never see a raw provider exception.

### Mock mode (runnable without API keys)

If `ANTHROPIC_API_KEY` is not set (the default for a cold clone), every agent transparently
falls back to a **deterministic, seeded mock generator** instead of failing the whole
pipeline. This means:

- The API is fully runnable and demoable with `docker-compose up` / `python run.py` with zero
  credentials.
- Mock output is clearly labelled (`"[mock] ..."` in text fields, `tokens_used: 0`) so it's
  never mistaken for a real model response.
- Set `AI_MOCK_MODE=false` to force real calls (and surface failures instead of degrading), or
  `AI_MOCK_MODE=true` to force mock mode even with a key configured (useful for demos/tests).

## Architecture

```
app/
  __init__.py          create_app() factory; wires extensions, blueprints, error handlers
  config.py            env-driven config classes (development/testing/production)
  extensions.py        db, migrate, cors, limiter singletons
  models/               SQLAlchemy models (see below)
  agents/
    base.py            shared BaseAgent: forced tool-call LLM invocation + mock-mode switch
    discovery.py        Agent 1
    scoring.py           Agent 2
    recommendation.py   Agent 3
  services/
    pipeline.py         PipelineOrchestrator -- runs the 3 agents in sequence, isolates
                         per-query failures, builds the /run response summary
    search_data.py       real (DataForSEO) + fallback search-volume/difficulty provider
    scoring_formula.py   the opportunity score formula (pure function, unit tested)
  api/
    profiles.py          profile + pipeline + query/recommendation-listing endpoints
    queries.py            single-query recheck endpoint
    errors.py             APIError + consistent {"error": {...}} response format
  utils/
    schemas.py            marshmallow request/query-param validation
    pagination.py          simple offset-based pagination helper
tests/
  test_scoring_formula.py  pure-function tests for the opportunity formula
  test_agents.py            agent tests against a fake Anthropic client (no network)
  test_api.py               end-to-end API tests (mock mode, no network)
migrations/                 Flask-Migrate/Alembic migrations
```

### Agent separation & failure isolation

Each agent is an independent class (`QueryDiscoveryAgent`, `VisibilityScoringAgent`,
`ContentRecommendationAgent`) sharing only `BaseAgent`'s LLM-calling plumbing -- no shared
mutable state. `PipelineOrchestrator.run()` (`app/services/pipeline.py`) is the only place
that sequences them:

1. **Agent 1** runs once. If it fails entirely, the whole run is marked `failed` immediately
   (there is nothing downstream to do without queries).
2. **Agent 2** runs once per discovered query, in a loop with a `try/except` around each
   iteration -- one query's scoring failure is logged and skipped, the rest continue. The run
   is only marked `failed` if *every* query failed, and `partial` if some (but not all) failed.
3. **Agent 3** runs once against the top not-visible queries by opportunity score. If it fails
   entirely, the run still completes (recommendations are additive, not required).

This means a single bad LLM response never takes down the whole pipeline run -- exactly the
"handle partial failures gracefully" requirement.

### Data models

| Model | Notes |
| :-- | :-- |
| `BusinessProfile` | UUID PK, `competitors` as JSON list, `to_dict_with_stats()` computes total queries / avg opportunity score / last run status on read (no denormalised counters to keep in sync) |
| `PipelineRun` | tracks `status` (`running` / `completed` / `partial` / `failed`), per-run counts, `tokens_used`, `error_message` |
| `DiscoveredQuery` | FK to both profile and run (a query "belongs" to the run that discovered it, but is queried by profile for the main listing endpoint); `visibility_status` is a denormalised enum (`visible`/`not_visible`) derived from `domain_visible` at write time, purely so the `?status=` filter can use a plain equality index instead of a boolean+null combination; `score_history` (JSON list of floats, capped at 20 entries) is appended to on every discovery/recheck scoring pass and powers the sparkline on the frontend query table; `cited_domains` (JSON list) is the domains Agent 2 simulated as likely cited for this query -- `domain_visible`/`visibility_position` are *derived* from whether/where the target's own domain appears in it, and the same list powers the dashboard's top-source-domains and share-of-voice aggregates (see `app/services/insights.py`) |
| `ContentRecommendation` | FK to profile, optionally to a single primary `query_uuid` (the API spec models one recommendation -> one query; the LLM can target multiple gap queries per recommendation, so we store the full set on generation but persist the primary one as `target_query_uuid` to match the spec's shape) |

All PKs are UUID strings (not auto-increment ints) so IDs are safe to expose in URLs and are
stable across environments. Timestamps use a shared `TimestampMixin`.

### Opportunity score formula

```
opportunity_score = 0.35 * volume_score
                   + 0.25 * difficulty_score
                   + 0.25 * visibility_gap_score
                   + 0.15 * intent_score
```

- **volume_score**: `log10(volume + 1) / log10(10_000 + 1)`, clipped to 1.0. Log-scaled
  because search volume is extremely right-skewed -- without log scaling, a handful of
  high-volume head terms would dominate the ranking and everything else would look
  indistinguishable near zero.
- **difficulty_score**: `(100 - competitive_difficulty) / 100`. Lower difficulty = easier to
  win = more of an "opportunity" rather than a slog.
- **visibility_gap_score**: the core gap signal. Not visible at all -> `1.0` (max opportunity).
  Visible -> the gap shrinks as rank improves: `(position - 1) * 0.15`, i.e. rank 1 is `0.0`
  (nothing left to win), rank 5+ still has meaningful room to move up.
- **intent_score**: commercial-intent multiplier -- `comparison: 1.0`, `transactional: 0.9`,
  `informational: 0.55`, `navigational: 0.35`. Comparison/"best of" queries convert far better
  than pure informational ones, so they're weighted up even at equal volume/difficulty.

Weights were chosen so that volume and the visibility gap dominate (the two clearest signals
for "is this worth doing and how big is the win"), difficulty is a meaningful secondary
factor, and intent acts as a lighter tie-breaker rather than a dominant one -- a huge
low-intent query can still outscore a tiny high-intent one, matching how this prioritisation
is actually made in practice. Full reasoning and code: `app/services/scoring_formula.py`.

The formula is a **pure function** (no DB/LLM access) specifically so it's cheaply unit
testable in isolation -- see `tests/test_scoring_formula.py` for monotonicity checks on each
factor.

### Dashboard insights aggregation

The frontend's "AI Search Visibility" dashboard (built to match a supplied Figma design) needs
figures no single existing endpoint provided -- total mentions, which third-party domains get
cited most, per-competitor share of voice, an opportunity-score trend. Rather than fabricate
these client-side, `app/services/insights.py::compute_profile_insights()` derives every one of
them from real `DiscoveredQuery` rows for the profile:

- **total_mentions / total_search_volume / total_visible_volume** -- straight counts/sums over
  `domain_visible` and `estimated_search_volume`.
- **top_source_domains** -- every domain in `cited_domains` across the profile's queries,
  tallied and ranked, *excluding* the target's own domain and its competitors (so this panel
  shows genuinely third-party sources -- G2, Reddit, Wikipedia, etc. -- rather than duplicating
  the brand-entity panel below it).
- **top_brand_entities** -- the same tally, restricted to *only* the target + its named
  competitors, with a human-readable name derived from the domain (`clearscope.io` -> `Clearscope`).
- **share_of_voice** -- for the target and each competitor, the percentage of the profile's
  queries where that domain appears in `cited_domains`. This is what powers the Share of Voice
  bar chart, with the target flagged `is_you: true`.
- **avg_opportunity_score_delta_pct** -- the percentage-point change in average opportunity
  score between the two most recent runs that actually scored queries. Returns `null` (not a
  fabricated 0) when there's no prior run to compare against -- the frontend only renders the
  trend badge when this is non-null.

This is computed in Python over the profile's rows (not SQL aggregation) because the
interesting fields are JSON arrays and per-profile row counts are small (a few dozen queries) --
an in-memory pass is simpler than coaxing SQLite's `json_each()` into a portable query. Covered
by `tests/test_insights.py` with hand-crafted rows pinning down the exact split/percentage math,
independent of the mock pipeline's randomness.

### Real third-party data: DataForSEO (optional)

`app/services/search_data.py` calls DataForSEO's `google_ads/search_volume/live` endpoint for
real monthly search volume and a competition index (mapped to `competitive_difficulty`) when
`DATAFORSEO_LOGIN`/`DATAFORSEO_PASSWORD` are set. **I did not have a funded DataForSEO trial
for this submission**, so by default it falls back to a deterministic, seeded estimator
(`_fallback`) that produces stable, realistic-looking numbers keyed off the query text --
this is clearly labelled via a `source` field (`"dataforseo"` vs `"fallback_estimate"`) and
documented here as an honest tradeoff rather than hidden. Any network/auth/quota failure from
the real endpoint also degrades to the fallback rather than crashing the pipeline.

### Error handling & HTTP status codes

Every error response has the same shape:

```json
{"error": {"code": "profile_not_found", "message": "...", "details": {}}}
```

- `400` -- validation errors (marshmallow), with per-field messages in `details`
- `404` -- profile/query not found
- `409` -- query's owning profile no longer exists (recheck endpoint)
- `429` -- rate limit exceeded on `/run` (5 requests/minute per client, via Flask-Limiter)
- `502` -- pipeline run failed entirely, or a single-query recheck failed
- `500` -- anything unexpected, logged server-side, never leaks a raw traceback to the client

## API reference

| Method | Path | Purpose |
| :-- | :-- | :-- |
| GET | `/api/v1/profiles` | List all profiles with summary stats (powers the Task 2 dashboard; not in the original endpoint list, added as a necessary extension) |
| POST | `/api/v1/profiles` | Register a business profile |
| GET | `/api/v1/profiles/{uuid}` | Profile + summary stats |
| POST | `/api/v1/profiles/{uuid}/run` | Run the full 3-agent pipeline (synchronous) |
| GET | `/api/v1/profiles/{uuid}/runs` | List pipeline run history for a profile |
| GET | `/api/v1/profiles/{uuid}/queries` | Discovered queries, filterable/paginated |
| GET | `/api/v1/profiles/{uuid}/insights` | Dashboard aggregates: mentions/volume totals, top source domains, top brand entities, share of voice by competitor, opportunity-score trend (not in the original endpoint list -- added to power the "AI Search Visibility" dashboard design without fabricating any numbers client-side) |
| GET | `/api/v1/profiles/{uuid}/recommendations` | Content recommendations, grouped by priority |
| POST | `/api/v1/queries/{uuid}/recheck` | Re-run Agent 2 for a single query |

`GET .../queries` supports `?min_score=`, `?status=visible|not_visible|unknown`,
`?search=` (case-insensitive substring match on query text), `?page=`, `?per_page=`.

## Bonus items implemented

- **Rate limiting** on `POST /profiles/{uuid}/run` (5/minute per client, Flask-Limiter).
- **Request/response validation** via marshmallow (`ProfileCreateSchema`, `QueryFilterSchema`).
- **Unit tests for agent logic with mocked LLM responses** (`tests/test_agents.py`, no network).
- **Structured logging with a correlation ID per pipeline run** -- `PipelineOrchestrator.run()`
  wraps the module logger in a `_RunLoggerAdapter` that prefixes every discovery/scoring/
  recommendation log line for that run with `[run=<uuid>]`, so a single run's log lines
  (including partial-failure warnings for individual queries) can be grepped together.
- **Docker Compose** (`docker-compose.yml` + `Dockerfile`, gunicorn in the container).

Not implemented: async execution + status polling (see below), and a Loom walkthrough
(no screen-recording capability in this environment).

## Tradeoffs & what's not done

- **Synchronous pipeline execution.** The assessment explicitly allows this ("you do not need
  to implement async processing"). A run of ~15 queries takes a few seconds in mock mode;
  real LLM calls would push this into the 10-30s range the brief anticipates. Async
  (Celery + a status-polling endpoint) would be the natural next step if this needed to scale
  beyond a single synchronous request.
- **DataForSEO is wired up but untested against the live API** (no funded trial available for
  this submission) -- see the "Real third-party data" section above.
- **Rate limiting** is in place on `/run` (5/min, in-memory store) as a bonus item; it is not
  applied to the read endpoints since they're not costly to serve.
- **No auth layer**, per the assessment's explicit scope.

## AI tools used

Built with Claude Code (Anthropic's CLI agent) for scaffolding, agent/prompt implementation,
and this README. All architectural choices (forced-tool-call structured output, mock-mode
fallback design, the opportunity score formula and its weights, failure-isolation strategy)
were directed and reviewed rather than accepted blindly -- see the reasoning documented
throughout this file.

## Testing

```bash
pytest
```

31 tests: pure-function tests for the opportunity formula, agent tests against a fake
Anthropic client (valid tool-call parsing + malformed-response fallback + citation-based
visibility derivation, no network calls), end-to-end API tests running the full pipeline in
mock mode (score history growing across rechecks, cited-domains/share-of-voice consistency,
search filtering), an orchestrator test covering the score-history cap, and hand-crafted
insights-aggregation tests pinning down the top-domains/brand-entities split and share-of-voice
math precisely.
