-- physical_activities: corrects Sailing, fills five rows that had no ratio and
-- adds 24 activities. Needs the study team's approval before it is run anywhere
-- a real participant can see it. Needs migrations/2026-12-24_activity_par.sql.
-- Safe to run twice.
--
-- PAR: FAO/WHO/UNU, Human Energy Requirements (2004), Annex 5.
--      https://www.fao.org/4/Y5686E/y5686e0e.htm
-- MET: Herrmann et al., 2024 Adult Compendium of Physical Activities,
--      J Sport Health Sci 13(1):6-12. https://pacompendium.com
--      A MET is used here as if it were a PAR, which is an approximation.
-- Where FAO gives only a female figure, it is in both columns.

BEGIN;

UPDATE public.physical_activities
SET par_male = 1.42, par_female = 1.54
WHERE pa_name = 'Sailing';

UPDATE public.physical_activities AS a
SET par_male = v.met, par_female = v.met
FROM (VALUES
    ('Walking for pleasure', 3.5),                                                              -- 17160
    ('Jogging, self-selected pace', 7.5),                                                       -- 12020
    ('Bodyweight exercises—squats, lunges, push-ups and crunches, general effort', 3.0),        -- 02056
    ('Weight training—multiple exercises, 8–15 repetitions at varied resistance', 3.5),         -- 02054
    ('Weightlifting, vigorous effort', 6.0)                                                     -- 02050
) AS v(pa_name, met)
WHERE a.pa_name = v.pa_name;

INSERT INTO public.physical_activities (pa_name, par_male, par_female)
SELECT v.pa_name, v.par_male, v.par_female
FROM (VALUES
    -- FAO/WHO/UNU Annex 5
    ('Swimming', 9.0, NULL::numeric),
    ('Sweeping', 2.3, 2.3),
    ('Mopping the floor', 4.4, 4.4),
    ('Washing clothes', 2.8, 2.8),
    ('Washing dishes', 1.7, 1.7),
    ('Ironing', 3.5, 1.7),
    ('Kneading dough', 3.4, 3.4),
    ('Looking after a child', 2.5, 2.5),
    ('Shopping', 4.6, 4.6),
    ('Carrying water', 4.5, 4.5),
    ('Sweeping the yard', 3.7, 3.6),
    ('Gardening', 3.3, 2.9),
    ('Digging', 5.6, 5.7),
    ('Farm weeding', 4.0, 3.7),
    -- Compendium 2024
    ('Yoga', 2.3, 2.3),                             -- 02150
    ('Surya namaskar', 3.5, 3.5),                   -- 02180
    ('Stretching', 2.3, 2.3),                       -- 02101
    ('Breathing exercise (pranayama)', 2.0, 2.0),   -- 02170
    ('Badminton', 5.5, 5.5),                        -- 15030
    ('Table tennis', 4.0, 4.0),                     -- 15660
    ('Cricket', 4.8, 4.8),                          -- 15150
    ('Skipping rope', 11.0, 11.0),                  -- 02068
    ('Stationary cycling', 6.8, 6.8),               -- 01200
    ('Cooking', 3.5, 3.5)                           -- 05049
) AS v(pa_name, par_male, par_female)
WHERE NOT EXISTS (
    SELECT 1 FROM public.physical_activities a WHERE a.pa_name = v.pa_name
);

COMMIT;
