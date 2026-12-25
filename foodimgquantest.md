# Technical Report: Food Image Identification & Quantification Pipeline

## 1. Overview

The food image identification and quantification pipeline (`food_id_agent`) is an asynchronous, multi-phase system that takes a meal photograph, identifies individual food items, matches them against a recipe database, and estimates portion weights in grams. It runs as a background RQ job and writes structured results to the `MealImageReview` table in Supabase.

**Code location:** `backend/food_id_agent/` (core pipeline) + `backend/services/food_id.py` (integration) + `backend/services/food_id_worker.py` (RQ worker)

---

## 2. Architecture

```
                        +-----------------+
                        |   Mobile App    |
                        |  (image upload) |
                        +--------+--------+
                                 |
                                 v
                    +------------+------------+
                    |  POST /recall/image     |
                    |  (routers/recall.py)    |
                    +------------+------------+
                                 |
                    +------------+------------+
                    |  log_recall_image()     |
                    |  (services/recall.py)   |
                    +------------+------------+
                                 |
              +------------------+------------------+
              |                                     |
     insert DietRecall                    insert MealImageReview
              |                                     |
              +------------------+------------------+
                                 |
                    +------------+------------+
                    |  enqueue_food_id_job()  |
                    |  (food_id_worker.py)    |
                    +------------+------------+
                                 |
                          Redis queue: food-id
                                 |
                    +------------+------------+
                    |  RQ Worker              |
                    |  run_food_id_job()      |
                    +------------+------------+
                                 |
                    +------------+------------+
                    |  identify_image_from_   |
                    |  url_sync()             |
                    |  (services/food_id.py)  |
                    +------------+------------+
                                 |
                    +------------+------------+
                    |  run_pipeline()         |
                    |  (orchestrator.py)      |
                    +------------+------------+
                                 |
            +--------------------+--------------------+
            |                    |                    |
     Phase 1: Scene       Phase 2: Search      Phase 3+4:
     Analysis (VLM)       (ADS API)            Match + Quantity (VLM)
            |                    |                    |
            +--------------------+--------------------+
                                 |
                    +------------+------------+
                    |  PipelineOutput         |
                    |  -> MealImageReview     |
                    |     tracked_foods_by_ai |
                    +-------------------------+
```

### 2.1 Component Summary

| Component | File | Role |
|-----------|------|------|
| Orchestrator | `food_id_agent/orchestrator.py` | Runs 4-phase pipeline, manages VLM/ADS clients |
| Phase 1: Scene Analysis | `food_id_agent/pipeline/phase1_scene.py` | VLM detects food items + plate context |
| Phase 2: Candidate Search | `food_id_agent/pipeline/phase2_search.py` | ADS recipe search by food terms |
| Phase 3: Recipe Matching | `food_id_agent/pipeline/phase3_match.py` | VLM selects best-match recipe |
| Phase 4: Quantity Estimation | `food_id_agent/pipeline/phase4_quantity.py` | VLM estimates serving weight |
| VLM Client (Protocol) | `food_id_agent/vlm/base.py` | Interface for structured VLM calls |
| VLM Client (OpenAI) | `food_id_agent/vlm/openai_client.py` | GPT-4o implementation |
| VLM Client (Ollama) | `food_id_agent/vlm/ollama_client.py` | Gemma4:26b implementation |
| ADS Client | `food_id_agent/ads_client.py` | Auth + recipe search against ADS API |
| Config | `food_id_agent/config.py` | Pydantic settings (env-driven) |
| Schemas | `food_id_agent/schemas.py` | Pydantic models for all I/O |
| Integration Layer | `services/food_id.py` | Downloads image, builds settings, calls pipeline |
| RQ Worker | `services/food_id_worker.py` | Background job runner, writes results to Supabase |
| Recall Service | `services/recall.py` | Entry point: image upload -> DietRecall + MealImageReview |
| AI Review (legacy) | `services/ai_review.py` | Separate GPT-4o compliance review (not part of pipeline) |

---

## 3. Pipeline Phases

### 3.1 Phase 1: Scene Analysis

**File:** `food_id_agent/pipeline/phase1_scene.py`
**VLM calls:** 1
**Purpose:** Detect all edible food/drink items in the image and characterize the plate context.

**Input:** Raw image bytes
**Output:** `SceneAnalysis` containing:
- `foods[]`: list of `FoodObject` (max 12)
  - `id`: short identifier
  - `description`: visual description
  - `visual_context`: placement, garnish, etc.
  - `search_terms`: 3-5 terms on a specificity gradient (exact local name -> common name -> preparation variant -> regional alias)
- `plate_context`: `PlateContext`
  - `container_type`: plate/bowl/etc.
  - `estimated_diameter_cm`: estimated plate diameter
  - `reference_objects`: objects usable for size reference
  - `fill_level_pct`: estimated fill percentage

**Key behaviors:**
- System prompt explicitly excludes non-food objects (plates, cutlery, fingers, background)
- Post-VLM deduplication by normalized description (`_dedupe_foods()`)
- Hard cap: `MAX_FOOD_ITEMS = 12`
- Uses JSON schema-constrained structured output

---

### 3.2 Phase 2: Candidate Search

**File:** `food_id_agent/pipeline/phase2_search.py`
**VLM calls:** 0 (ADS API only)
**Purpose:** For each detected food, search the ADS recipe database using all search terms to build a candidate pool.

**Input:** List of `FoodObject` from Phase 1
**Output:** `dict[str, list[RecipeSearchResult]]` (food_id -> candidate recipes)

**Key behaviors:**
- Fires all (food x search_term) pairs concurrently via `asyncio.gather`
- Concurrency limit: `SEARCH_CONCURRENCY = 8`
- Page size per search: `SEARCH_PAGE_SIZE = 12`
- Deduplication by `recipeCode` per food (first occurrence wins, preserving ADS relevance ranking)
- ADS endpoint: `GET /api/v1/recipes/search`
- ADS auth: OAuth2 password grant with JWT refresh (`ads_client.py:74-148`)

**ADS response fields used:**
`recipeCode`, `recipeName`, `recipeCategory`, `Recipe_Description`, `recipeWeightG`, `Energy_Kcal`, `Portion`

---

### 3.3 Phase 3: Recipe Matching

**File:** `food_id_agent/pipeline/phase3_match.py`
**VLM calls:** 1-3 (initial + up to 2 broadening iterations)
**Purpose:** VLM examines the food image alongside candidate recipes and selects the best match with a confidence score.

**Input:** Image bytes, `FoodObject`, candidate pool from Phase 2
**Output:** `MatchDecision` containing:
- `status`: `"accepted"` | `"accepted_flagged"` | `"unidentified"` | `"not_found"`
- `matched`: `MatchCandidate` or None
- `match_confidence`: float 0.0-1.0
- `reasoning`: string explanation
- `candidates_considered`: top-3 candidates (even if unmatched)

**Decision thresholds:**
| Threshold | Value | Status |
|-----------|-------|--------|
| `ACCEPT_THRESHOLD` | 0.75 | `accepted` |
| `FLAG_THRESHOLD` | 0.45 | `accepted_flagged` |
| Below `FLAG_THRESHOLD` | < 0.45 | Broaden search or `unidentified` |

**Broadening loop:**
- Max iterations: `MAX_BROADEN_ITERATIONS = 2`
- If VLM returns `broadened_search_terms`, re-search ADS with more generic terms
- Re-run matching on new candidate pool
- If no broadened terms returned, exit loop

**Final fallback statuses:**
- `unidentified`: candidates existed but none cleared threshold
- `not_found`: no candidates found at all

---

### 3.4 Phase 4: Quantity Estimation

**File:** `food_id_agent/pipeline/phase4_quantity.py`
**VLM calls:** 1
**Purpose:** Estimate the visible quantity in grams, using two methods depending on whether the matched recipe has a known standard weight.

**Input:** Image bytes, `MatchDecision` from Phase 3
**Output:** `QuantityEstimate` or `None` (if match status is not accepted/accepted_flagged)

**Method 1: Serving Multiplier (preferred)**
- Condition: `recipe.recipe_weight_g is not None`
- VLM estimates a multiplier relative to the known standard serving weight
- Output: `quantity_g = multiplier * recipe_weight_g`
- Returns min/max range
- Confidence: `"high"` if accepted, `"medium"` if accepted_flagged

**Method 2: Category Prior fallback**
- Condition: `recipe.recipe_weight_g is None`
- VLM estimates grams directly using visual reference hierarchy:
  ```
  hand in frame > cutlery > known-size food items > standard steel plate
  ~26cm > standard bowl ~300-400ml > prior-only
  ```
- Confidence: always `"low"`
- No anchor to a known weight

---

## 4. VLM Interface

### 4.1 Protocol

**File:** `food_id_agent/vlm/base.py`

```python
class VLMClient(Protocol):
    async def complete_structured(
        self,
        *,
        image_bytes: bytes,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict,
    ) -> dict: ...
```

All phases use JSON schema-constrained structured output to minimize parsing errors.

### 4.2 Implementations

| Backend | Model | File | Schema enforcement |
|---------|-------|------|--------------------|
| OpenAI | `gpt-4o` | `vlm/openai_client.py` | `response_format: {type: "json_schema", strict: true}` |
| Ollama | `gemma4:26b` | `vlm/ollama_client.py` | `format=json_schema` parameter |

### 4.3 VLM Call Count Per Image

| Phase | VLM calls |
|-------|-----------|
| Phase 1 | 1 |
| Phase 2 | 0 |
| Phase 3 | 1-3 (per food item) |
| Phase 4 | 1 (per matched food) |
| **Total (per food)** | **3-5** |
| **Total (N foods)** | **2N+1 to 4N+1** |

---

## 5. ADS Integration

### 5.1 Authentication

**File:** `food_id_agent/ads_client.py`
- OAuth2 password grant: `POST /api/v1/auth/login`
- Token refresh: `POST /api/v1/auth/refresh`
- JWT expiry checked via decoded `exp` claim
- Refresh margin: 5 minutes before expiry
- Concurrent refresh guarded by `asyncio.Lock`
- 401 retry: up to 3 attempts (refresh -> re-login)

### 5.2 Recipe Search

**Endpoint:** `GET /api/v1/recipes/search`
**Parameters used:** `search_term`, `page`, `page_size`
**Default page size:** 12 (set by Phase 2)

### 5.3 ADS Base URL

Default: `https://datatools.sjri.res.in/ADS` (configurable via `ADS_BASE_URL` env var)

---

## 6. Configuration

**File:** `food_id_agent/config.py`

| Setting | Env var | Default | Description |
|---------|---------|---------|-------------|
| `vlm_backend` | `VLM_BACKEND` | `"ollama"` | `"openai"` or `"ollama"` |
| `openai_api_key` | `OPENAI_API_KEY` | `""` | OpenAI API key |
| `openai_model` | `OPENAI_MODEL` | `"gpt-4o"` | OpenAI model name |
| `ollama_host` | `OLLAMA_HOST` | `"http://10.60.23.101:11434"` | Ollama server URL |
| `ollama_model` | `OLLAMA_MODEL` | `"gemma4:26b"` | Ollama model name |
| `ads_base_url` | `ADS_BASE_URL` | `"https://datatools.sjri.res.in/ADS"` | ADS API base |
| `ads_username` | `ADS_USERNAME` | `"test55@example.com"` | ADS login email |
| `ads_password` | `ADS_PASSWORD` | `"test12"` | ADS login password |

**Note:** `services/food_id.py` overrides config from environment variables at runtime, ignoring `.env` file (`_env_file=None`).

---

## 7. Integration & Job Execution

### 7.1 Entry Point

**Route:** `POST /api/v1/recall/image` (`routers/recall.py:170`)
**Handler:** `log_recall_image()` (`services/recall.py:534`)

**Flow:**
1. Receives `image_url_pre` and/or `image_url_post`
2. Inserts row into `DietRecall` table
3. Inserts row into `MealImageReview` table with `review_status: "pending"`
4. Sets `tracked_foods_by_ai: "__processing__"` sentinel
5. Enqueues RQ job on `food-id` queue

### 7.2 RQ Worker

**File:** `services/food_id_worker.py`
**Queue name:** `food-id` (env: `FOOD_ID_QUEUE_NAME`)
**Job timeout:** 3600 seconds (1 hour) (env: `FOOD_ID_JOB_TIMEOUT_SECONDS`)

**Pre-meal job:** `run_food_id_job()`
- Calls `identify_image_from_url_sync()`
- Writes result JSON to `MealImageReview.tracked_foods_by_ai`
- On failure: writes `"__failed__"` sentinel

**Post-meal job:** `run_food_id_job_post()`
- Same flow, writes to `MealImageReview.tracked_foods_by_ai_post`
- Fully independent of pre-meal job

### 7.3 Image Download

**File:** `services/food_id.py:40-43`
- Downloads image via `httpx.AsyncClient` with 120s timeout
- Passes raw bytes to pipeline

---

## 8. Data Schemas

### 8.1 Pipeline Output

```python
class PipelineOutput(BaseModel):
    analysis_id: str           # run UUID
    foods: list[FoodResult]    # per-food results
    plate_context: PlateContext # scene-level context
    flags: list[str]           # human-review flags
```

### 8.2 Per-Food Result

```python
class FoodResult(BaseModel):
    food_id: str
    match: MatchDecision
    quantity: QuantityEstimate | None  # None if not matched
```

### 8.3 Match Decision

```python
class MatchDecision(BaseModel):
    food_id: str
    status: Literal["accepted", "accepted_flagged", "unidentified", "not_found"]
    matched: MatchCandidate | None
    match_confidence: float      # 0.0-1.0
    reasoning: str
    candidates_considered: list[MatchCandidate]  # top-3
```

### 8.4 Quantity Estimate

```python
class QuantityEstimate(BaseModel):
    food_id: str
    quantity_g: float            # midpoint estimate
    quantity_g_min: float        # lower bound
    quantity_g_max: float        # upper bound
    serving_multiplier: float | None
    quantity_confidence: Literal["high", "medium", "low"]
    quantity_method: Literal["serving_multiplier", "category_prior_fallback"]
    estimation_reasoning: str
```

### 8.5 Match Candidate

```python
class MatchCandidate(BaseModel):
    recipe_code: str
    recipe_name: str | None
    recipe_category: str | None
    recipe_description: str | None
    recipe_weight_g: float | None
    energy_kcal: float | None
    portion: float | None
```

---

## 9. Storage

### 9.1 MealImageReview Table

| Column | Type | Description |
|--------|------|-------------|
| `id` | UUID | Review row ID |
| `user_id` | text | User identifier |
| `diet_recall_id` | UUID | FK to DietRecall |
| `pre_image_id` | text | Pre-meal image URL |
| `post_image_id` | text | Post-meal image URL |
| `review_status` | text | `"pending"` / `"approved"` / `"rejected"` |
| `tracked_foods_by_ai` | jsonb/text | Pipeline output JSON (pre-meal) |
| `tracked_foods_by_ai_post` | jsonb/text | Pipeline output JSON (post-meal) |
| `created_at` | timestamptz | Creation timestamp |

**Sentinel values:**
- `"__processing__"`: job enqueued, awaiting result
- `"__failed__"`: job failed

### 9.2 DietRecall Table

| Column | Type | Description |
|--------|------|-------------|
| `ID` | UUID | Recall row ID |
| `user_id` | text | User identifier |
| `Date` | date | Meal date |
| `Time` | time | Meal time |
| `plan_id` | text | FK to meal plan |
| `meal_slot` | text | breakfast/lunch/dinner/snack |
| `image_url_pre` | text | Pre-meal image URL |
| `image_url_post` | text | Post-meal image URL |
| `did_eat_as_planned` | bool | Compliance flag |
| `Food_Name_desc` | text | Recipe code (if manually confirmed) |
| `Food_Qty` | float | Quantity (if manually confirmed) |
| `GL` | float | Glycemic load (if confirmed) |

---

## 10. Logging & Debugging

**File:** `food_id_agent/logging_utils.py`

- Per-run log files: `logs/<run_id>.log`
- Run ID: 12-char hex UUID
- Log level: DEBUG (all phases)
- FileHandler attached for duration of pipeline run, removed on exit
- Concurrent runs write to separate files

---

## 11. Critical Observations

### 11.1 VLM Call Volume

Each image triggers 2N+1 to 4N+1 VLM calls (where N = number of detected foods). For a plate with 5 items, this is 11-21 VLM API calls. At GPT-4o pricing, this is expensive per image.

### 11.2 No Image Pre-processing

Images are sent to the VLM at full resolution. No resizing, cropping, or compression is performed before the VLM call. Large images increase latency and cost.

### 11.3 No Caching

Identical images submitted multiple times will trigger full re-analysis. No perceptual hash or content-addressed cache exists.

### 11.4 ADS as Single Recipe Source

Phase 2 searches only the external ADS API. The local Supabase `Recipe` table (which has ~5000 recipes with full nutrition data) is not queried during food identification. The ADS and Supabase recipe databases may have different coverage.

### 11.5 Quantity Estimation Accuracy

- Method 1 (serving multiplier) depends on `recipe_weight_g` being populated in ADS. If ADS doesn't have this field, falls back to Method 2.
- Method 2 (direct gram estimation) is VLM-only with no anchor, producing low-confidence estimates.
- The reference object hierarchy (hand, cutlery, plate size) is prompt-only — no actual object detection or size estimation is performed.

### 11.6 Broadening Loop Risk

Phase 3 can loop up to 2 times, each time re-searching ADS and re-querying the VLM. Worst case: 3 VLM calls + 3 ADS searches per food item. No timeout per iteration.

### 11.7 No Fallback for VLM Schema Violations

While JSON schema-constrained output reduces malformed responses, the code does not validate Pydantic models after VLM response (despite the docstring in `vlm/base.py:15-17` noting this). A semantically invalid but schema-conformant response (e.g., `quantity_g_min > quantity_g_max`) would propagate silently.

### 11.8 Post-meal Image Pipeline Independence

Post-meal identification is fully independent of pre-meal. Results are stored in separate columns (`tracked_foods_by_ai_post`). No comparison or consumption estimation is performed between pre and post images.

### 11.9 ai_review.py is Separate

`services/ai_review.py` is a standalone GPT-4o compliance review that produces free-text analysis. It is NOT part of the food_id_agent pipeline. It does not produce structured food/quantity data.

### 11.10 Hardcoded ADS Credentials

Default ADS credentials (`test55@example.com` / `test12`) are in `config.py`. These are defaults only — production uses environment variables — but they are committed to the repo.

### 11.11 Job Timeout

The RQ job timeout is 3600 seconds (1 hour). This is very generous for a pipeline that should complete in 30-120 seconds. A stuck VLM call or ADS request could hold a worker for an extended period.

### 11.12 No Rate Limiting

No rate limiting on image submissions. A user could flood the `food-id` queue with requests, each consuming multiple VLM API calls.

---

## 12. File References

| Component | File | Key lines |
|-----------|------|-----------|
| Orchestrator | `backend/food_id_agent/orchestrator.py` | 27-149 |
| Phase 1: Scene | `backend/food_id_agent/pipeline/phase1_scene.py` | 82-91 |
| Phase 2: Search | `backend/food_id_agent/pipeline/phase2_search.py` | 10-34 |
| Phase 3: Match | `backend/food_id_agent/pipeline/phase3_match.py` | 80-133 |
| Phase 4: Quantity | `backend/food_id_agent/pipeline/phase4_quantity.py` | 36-96 |
| VLM Protocol | `backend/food_id_agent/vlm/base.py` | 4-19 |
| VLM OpenAI | `backend/food_id_agent/vlm/openai_client.py` | 15-62 |
| VLM Ollama | `backend/food_id_agent/vlm/ollama_client.py` | 16-51 |
| ADS Client | `backend/food_id_agent/ads_client.py` | 55-188 |
| Config | `backend/food_id_agent/config.py` | 6-23 |
| Schemas | `backend/food_id_agent/schemas.py` | 1-65 |
| Integration | `backend/services/food_id.py` | 30-75 |
| RQ Worker | `backend/services/food_id_worker.py` | 10-103 |
| Recall entry | `backend/services/recall.py` | 534-639 |
| AI Review (legacy) | `backend/services/ai_review.py` | 18-54 |
| Redis config | `backend/core/redis_client.py` | 11-12 |
| Frontend display | `frontend/src/components/image-review-modal.tsx` | 46, 437, 537-539 |
