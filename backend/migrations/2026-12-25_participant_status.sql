-- Where a participant stands in the study. Set by hand by staff; a participant
-- with no row is active. Additive: nothing existing changes.
CREATE TABLE IF NOT EXISTS "ParticipantStatus" (
    user_id    text PRIMARY KEY,
    status     text NOT NULL CHECK (status IN ('active', 'completed', 'lost_to_follow_up', 'discontinued')),
    note       text,
    changed_by text,
    changed_at timestamptz NOT NULL DEFAULT now()
);

-- Read and written by the backend only (service role).
ALTER TABLE "ParticipantStatus" ENABLE ROW LEVEL SECURITY;
GRANT ALL ON "ParticipantStatus" TO service_role;

-- Make the API see the new table without a restart.
NOTIFY pgrst, 'reload schema';
