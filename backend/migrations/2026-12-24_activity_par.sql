-- Physical activity ratios (multiples of resting energy) by sex. The backend
-- turns them into kcal per minute for each participant (services/activity.py).
-- The values themselves are loaded separately.
ALTER TABLE public.physical_activities
    ADD COLUMN IF NOT EXISTS par_male numeric,
    ADD COLUMN IF NOT EXISTS par_female numeric;

NOTIFY pgrst, 'reload schema';
