-- Meals photographed in the app and read on the participant's phone (/api/v2).
-- Additive: nothing existing changes.

-- What the model said. Insert only: a "try again" adds the next attempt.
CREATE TABLE IF NOT EXISTS "MealImageReading" (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_reading_id uuid NOT NULL,          -- the phone's id for the meal
    attempt           integer NOT NULL DEFAULT 1,
    recall_id         text NOT NULL,
    review_id         uuid NOT NULL,
    user_id           text NOT NULL,
    model             text,
    prompt_version    text,
    status            text NOT NULL CHECK (status IN ('ok', 'no_food', 'partial', 'failed')),
    error_kind        text,
    latency_ms        integer,
    prompt_tokens     integer,
    cached_tokens     integer,
    completion_tokens integer,
    cost_usd          numeric,
    items             jsonb NOT NULL DEFAULT '[]',
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (client_reading_id, attempt)
);

CREATE INDEX IF NOT EXISTS meal_image_reading_user_idx ON "MealImageReading" (user_id, created_at);

-- One row per photo meal: what the participant said, and what the matching
-- function and study staff decided. recall_id is the meal's DietRecall."ID".
CREATE TABLE IF NOT EXISTS "PhotoMeal" (
    recall_id      text PRIMARY KEY,
    review_id      uuid NOT NULL,
    user_id        text NOT NULL,
    state          text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'rejected', 'deleted')),
    model          text,
    prompt_version text,
    reading_status text,
    items          jsonb NOT NULL DEFAULT '[]',
    confirmed      boolean NOT NULL DEFAULT false,
    feedback       text,
    revision       integer NOT NULL DEFAULT 0,
    match_status   text NOT NULL DEFAULT 'none' CHECK (match_status IN ('none', 'matched', 'verified')),
    matches        jsonb,
    match_method   text,
    matched_at     timestamptz,
    staff_items    jsonb,
    verified_by    text,
    verified_at    timestamptz,
    extra_row_ids  jsonb NOT NULL DEFAULT '[]',  -- the meal's other DietRecall rows, one per further dish
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS photo_meal_user_idx ON "PhotoMeal" (user_id);
CREATE INDEX IF NOT EXISTS photo_meal_review_idx ON "PhotoMeal" (review_id);

-- No policies: only the backend's service key reads or writes these tables.
ALTER TABLE "MealImageReading" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "PhotoMeal" ENABLE ROW LEVEL SECURITY;
GRANT ALL ON TABLE "MealImageReading" TO service_role;
GRANT ALL ON TABLE "PhotoMeal" TO service_role;
