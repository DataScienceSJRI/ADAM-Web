-- One row per photo reading by the SODIET See engine (/api/v2). Insert only.
-- Additive: nothing existing changes.
CREATE TABLE IF NOT EXISTS "MealImageReading" (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id         uuid NOT NULL,
    image             text NOT NULL CHECK (image IN ('pre', 'post')),
    model             text,
    prompt_version    text,
    prompt_tokens     integer,
    cached_tokens     integer,
    completion_tokens integer,
    cost_usd          numeric,
    latency_ms        integer,
    raw_reply         text,
    parsed_items      jsonb,
    error             text,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS meal_image_reading_review_idx ON "MealImageReading" (review_id);

-- No policies: only the backend's service key reads or writes this table.
ALTER TABLE "MealImageReading" ENABLE ROW LEVEL SECURITY;
GRANT ALL ON TABLE "MealImageReading" TO service_role;
