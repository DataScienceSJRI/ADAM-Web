# Planner combination harness

Runs the real weekly planner for thousands of made-up people (or, on a machine
that holds a database dump, for the real ones) against an in-memory copy of the
database, checks what comes out, and says exactly how two versions of the code
differ. No network, no Supabase, no Redis.

Nothing here is collected by `tests/run.sh`; it is run by hand.

## Commands

Run from `backend/`, with the packages of `requirements.txt` (PuLP must be 3.x).

```sh
# 1. Turn a `supabase db dump --use-copy` data.sql into two pickles.
#    people.pkl holds participant data: keep it outside the repo, never copy it off the machine.
python tests/harness/export.py ~/supabase-backups/<date> /some/private/dir

# 2. The optimisation problem each made-up person would get (no solving, deterministic).
python tests/harness/sweep.py --tree . --catalogue catalogue.pkl --mode fingerprint --out new.jsonl.gz

# 3. The same, solved, through the real _run_plan_background (slow: see below).
python tests/harness/sweep.py --tree . --catalogue catalogue.pkl --mode solve --every 10 --time-limit 120 --out new-solve.jsonl.gz

# 4. Only the swap path's eligible recipes (no plan; a few minutes).
python tests/harness/sweep.py --tree . --catalogue catalogue.pkl --mode swap --out swap.jsonl.gz

# 5. The real participants (only where people.pkl lives).
python tests/harness/sweep.py --tree . --catalogue catalogue.pkl --people people.pkl --mode fingerprint --out real.jsonl.gz

# 6. Compare two versions. --fixes exits 1 on a difference none of the December 2026 fixes explains.
python tests/harness/compare.py base.jsonl.gz new.jsonl.gz --fixes --report report.md
```

In solve mode a different menu or outcome from the *same* problem is listed as
"solver timing", not as unexplained: the code asked the same question.

`--tree` takes the repo root or a `backend/` directory, so another version is
just another checkout:

```sh
git worktree add /tmp/before <commit> && python tests/harness/sweep.py --tree /tmp/before ...
```

After changing `invariants.py`, `rejudge.py` judges saved results again without
re-running the planner.

Useful options: `--groups core,override`, `--ids file`, `--every N`,
`--random N` (size of the random group), `--workers N`, `--seed N`.

On a shared machine, start it under `nice`, set `OMP_NUM_THREADS=1
OPENBLAS_NUM_THREADS=1 TMPDIR=<work dir>`, and check the load before choosing
`--workers`. Only the code, `catalogue.pkl` and made-up people need to be there.

## What differs from production

| | |
|---|---|
| Database | `tests/fake_db.FakeDB`, plus ordering and column selection |
| "Today" | fixed at 2026-12-24; plans start Monday 2026-12-28 |
| CBC | **one thread** (production: six) so a solve repeats; `--time-limit` caps each solve (production: 600 s) |
| Retry waits | the data loader's back-off sleeps are skipped |
| Jobs, notifications | not sent |

One thread is slower than production and can end on a different, equally legal,
menu. A time limit makes results depend on how busy the machine is: use solve
mode to check menus, and fingerprint mode to prove two versions equal.

## Fingerprint

At the moment the planner hands its problem to CBC, the harness hashes it twice:
`strict` (as built) and `canonical` (variables named by meal, role and recipe,
constraints sorted). Equal `canonical` hashes mean the solver is asked the same
question, whatever the row order.

## Made-up people

`core` diet word x allergy x menu; `meat` non-veg types x days; `body` sex, age,
BMI, activity, portion answers, plan week; `recall` diet histories with second
and third dishes; `taste` likes and dislikes; `override` the accounts
`routers/plan.py` treats by hand (their ids are read from that file, not copied
here); `fault` a table that fails to load; `oldcolumn` rows from before
`dietary_type`; `random` any mixture.

## Checks

`invariants.py` judges food by ingredient, recipe and subcategory **names** and
never calls `services/*`, so a filter cannot vouch for itself. `strong` means an
ingredient says so, `possible` only the recipe's own name.

| check | meaning |
|---|---|
| `list_*` | an approved recipe the person must not have survived the planner's filters |
| `swap_*` | the swap path (`services/replacement.py`) could offer it |
| `pool_*` | it reached this run's candidates |
| `menu_*` | it is in the written plan |
| `*_allergy_exact_code` / `_allergy_family` | holds the saved code / the same kind of food |
| `*_diet`, `*_nonveg_type`, `*_dislike` | against diet word, chosen meat types, disliked recipes |
| `unknown_diet_planned`, `crashed` | |
| solve mode | `meal_without_main`, `staple_as_companion`, `gl_per_meal`, `gl_per_day`, `energy_band` (against the caps the solver was given), `meat_on_other_day`, `meat_days_short`, `override_*` |

## Limits

* Name matching is blunt. Read a new hit before believing it.
* An ingredient list that is wrong or missing in the catalogue is invisible to
  both the planner and these checks.
* The fake database is not PostgREST: row caps, column types and SQL errors are
  only imitated.
* Real participants are replayed from their latest finished onboarding.
