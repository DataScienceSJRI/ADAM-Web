-- Participants' ratings of the dish and category pictures, given in the app by a
-- long press (POST /api/v2/image-feedback). Additive: nothing existing changes.

-- Insert only. Rating a picture again adds a row; analysis takes the newest per
-- participant, code and image_sha256.
create table if not exists public."ImageFeedback" (
    id                 uuid primary key default gen_random_uuid(),
    client_feedback_id uuid not null unique,   -- the phone's id for this answer
    user_id            text not null,          -- from the token, never the body
    picture_kind       text not null check (picture_kind in ('dish', 'category')),
    code               text not null,          -- Recipe_Code, or category code (D1, D1A)
    rating             smallint not null check (rating between 1 and 5),
    issues             text[] not null default '{}',
    note               text check (char_length(note) <= 200),
    variant            text not null check (variant in ('small', 'large')),
    image_version      integer not null,       -- the app's recipeImageVersion
    image_sha256       text,                   -- of the file the participant was looking at
    shown_px           integer,                -- width on screen, logical pixels
    app_version        text,
    created_at         timestamptz not null default now()
);

create index if not exists image_feedback_picture_idx on public."ImageFeedback" (picture_kind, code);
create index if not exists image_feedback_user_idx on public."ImageFeedback" (user_id, created_at);

-- No policies: only the backend's service key reads or writes this table.
alter table public."ImageFeedback" enable row level security;
grant all on table public."ImageFeedback" to service_role;

-- So that the API layer sees the new table straight away.
notify pgrst, 'reload schema';
