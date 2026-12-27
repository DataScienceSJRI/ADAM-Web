-- A short dish name for places where the full recipe name does not fit, such as
-- the meal card. Additive: Recipe_Name is unchanged, and null means no short name.
-- Load with scripts/import_short_names.py.

alter table public."Recipe" add column if not exists "Short_Name" text;

-- So that the API layer sees the new column straight away.
notify pgrst, 'reload schema';
