-- Other names a recipe can be found by: the original source title and the
-- generated alternate names, one row per recipe. Additive; the backend reads it
-- into its search index and works without it (main names only).
-- Load with scripts/import_recipe_names.py.

create table if not exists public.recipe_alternate_names (
  recipe_code  text primary key references public."Recipe"("Recipe_Code") on delete cascade,
  source_title text,
  names        text[] not null default '{}'
);

-- Only the backend (service role) reads it.
alter table public.recipe_alternate_names enable row level security;
grant select, insert, update, delete on public.recipe_alternate_names to service_role;
