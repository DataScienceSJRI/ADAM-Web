"""Runs the real planner for one person against an in-memory database.

Nothing in the code under test is edited. From outside, the harness:

  * swaps the Supabase client for tests/fake_db.FakeDB (plus ordering and
    column selection, which the planner relies on),
  * blocks every network connection and stubs the queue and notifications,
  * pins "today", so recall windows do not move between runs,
  * forces CBC to one thread (production uses six), so a solve repeats,
  * reads the optimisation problem at the moment it is handed to CBC,
  * notes which recipes survive the planner's filters, and which a swap could
    still offer (services/replacement.py).

One process can load only one code tree, so callers use one worker per tree.
"""
from __future__ import annotations

import datetime as _datetime
import hashlib
import io
import json
import logging
import os
import re
import socket
import sys
import tempfile
import time
import traceback
import warnings
from pathlib import Path

TODAY = _datetime.date(2026, 12, 24)      # the date of the export the catalogue came from
PLAN_START = _datetime.date(2026, 12, 28)  # a Monday

PEOPLE_TABLES = (
    "BE_Basic_Details", "BE_Onboarding_Sessions", "BE_Preference_onboarding",
    "BE_Preference_onboarding_details", "DietRecall", "Recommendation", "Recipes_LU",
    "Usual_Portion_Size_Answers", "UserRoles",
)


class _Captured(BaseException):
    """Ends a fingerprint run. A BaseException, so no handler in the planner eats it."""


class _FrozenDate(_datetime.date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


def _backend_dir(tree: str) -> Path:
    path = Path(tree).resolve()
    return path / "backend" if (path / "backend").is_dir() else path


def _block_network() -> None:
    internet = (socket.AF_INET, socket.AF_INET6)
    connect, connect_ex, sendto = socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto

    def refuse(*_a, **_k):
        raise OSError("the harness does not use the network")

    def guarded(original):
        def call(sock, *args):
            if sock.family in internet:
                refuse()
            return original(sock, *args)
        return call

    socket.getaddrinfo = refuse
    socket.socket.connect = guarded(connect)
    socket.socket.connect_ex = guarded(connect_ex)
    socket.socket.sendto = guarded(sendto)


def _database_class():
    from postgrest.exceptions import APIError
    from tests.fake_db import FakeDB, _Query, _Result

    class Query(_Query):
        def __init__(self, db, table):
            super().__init__(db, table)
            self.sorts, self.wanted = [], None

        def select(self, columns="*", *more, **_):
            text = ",".join([columns, *more])
            if text.strip() != "*" and "(" not in text:
                names = [n.strip().strip('"') for n in re.findall(r'"[^"]*"|[^,]+', text)]
                self.wanted = [n for n in names if n and n != "*"] or None
            return self

        def order(self, column, desc=False, **_):
            self.sorts.append((column, desc))
            return self

        def in_(self, column, values):
            wanted = set(values)
            return self._where(lambda r: r.get(column) in wanted)

        def execute(self):
            if self.action != "select":
                return super().execute()
            if self.table_name in self.db.broken:
                raise APIError({"code": "57014", "message": f"{self.table_name} is unavailable"})
            rows = self.db.tables.get(self.table_name, [])
            found = [r for r in rows if all(test(r) for test in self.filters)]
            for column, desc in reversed(self.sorts):  # Postgres: nulls last ascending, first descending
                found.sort(key=lambda r: (r.get(column) is None, r.get(column)), reverse=desc)
            total = len(found)
            if self.window:
                found = found[self.window[0]:self.window[1]]
            if self.wanted:
                data = [{name: r.get(name) for name in self.wanted} for r in found]
            else:
                data = [dict(r) for r in found]
            if self.single_mode == "maybe":
                return _Result(data[0], 1) if data else None
            if self.single_mode == "single":
                if len(data) != 1:
                    raise APIError({"code": "PGRST116", "message": "expected one row"})
                return _Result(data[0], 1)
            return _Result(data, total)

    class Database(FakeDB):
        def __init__(self, shared: dict, own: dict, broken=()):
            super().__init__(broken=broken)
            self.tables = dict(shared)  # catalogue rows are never written, so not copied
            for name in PEOPLE_TABLES:
                self.tables[name] = [dict(r) for r in own.get(name, [])]

        def table(self, name):
            return Query(self, name)

        from_ = table

    return Database


class Harness:
    def __init__(self, tree: str, catalogue: dict, time_limit: int | None = None):
        self.tree = _backend_dir(tree)
        self.catalogue = catalogue
        self.time_limit = time_limit
        self.mode = "fingerprint"
        self.captures: list = []
        self.codes = recipe_codes(catalogue)
        self.position = {code: i for i, code in enumerate(self.codes)}
        self._boot()

    # -- setup ------------------------------------------------------------
    def _boot(self) -> None:
        os.environ.update(
            SUPABASE_URL="http://supabase.invalid",
            SUPABASE_SERVICE_KEY="header.payload.signature",
            SUPABASE_KEY="header.payload.signature",
            REDIS_URL="redis://redis.invalid:6379/1",
            NO_PROXY="*",
        )
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "DEBUG_OPTIMIZER", "PORTION_ANSWERS_TABLE"):
            os.environ.pop(name, None)
            os.environ.pop(name.lower(), None)
        _block_network()
        import dotenv
        dotenv.load_dotenv = lambda *a, **k: False
        warnings.filterwarnings("ignore")
        logging.disable(logging.CRITICAL)

        sys.path.insert(0, str(self.tree))
        os.chdir(tempfile.mkdtemp(prefix="planner-"))  # the planner writes CSVs where it runs

        import pulp
        import core.supabase
        import routers.plan as plan
        import services.adaptive_preferences as adaptive
        import services.data_loader as loader
        import services.notify
        import services.plan_retry_sweep as sweep
        import services.profile_builder as profiles
        import services.recommendation_writer as writer
        from models.schemas import GeneratePlanRequest

        if not Path(plan.__file__).resolve().is_relative_to(self.tree):
            raise RuntimeError(f"imported the planner from {plan.__file__}, not {self.tree}")

        import services.replacement as swaps

        self.plan, self.loader, self.profiles, self.swaps = plan, loader, profiles, swaps
        self.supabase, self.request_class = core.supabase, GeneratePlanRequest
        self.Database = _database_class()
        self.db = self.Database(self.catalogue, {})
        core.supabase._new_client = lambda: self.db
        core.supabase.create_client = lambda *a, **k: self.db

        for module in (plan, adaptive, writer):
            module.date = _FrozenDate
        plan._schedule_next_week_job = lambda *a, **k: None
        plan._schedule_day4_checkin = lambda *a, **k: None
        services.notify.notify = lambda *a, **k: True
        sweep.reset_auto_retry = lambda *a, **k: None
        self._patch_solver(pulp)
        self._wrap_planner(plan)

    def _patch_solver(self, pulp) -> None:
        harness, base_command, base_solve = self, pulp.PULP_CBC_CMD, pulp.LpProblem.solve

        class OneThread(base_command):
            def __init__(self, *args, **kwargs):
                kwargs["threads"] = 1
                kwargs["msg"] = False
                if harness.time_limit and kwargs.get("timeLimit"):
                    kwargs["timeLimit"] = min(kwargs["timeLimit"], harness.time_limit)
                super().__init__(*args, **kwargs)

        def solve(problem, solver=None, **kwargs):
            info = fingerprint(problem, sys._getframe(1).f_locals)
            harness.captures.append(info)
            if harness.mode == "fingerprint":
                raise _Captured()
            started = time.time()
            status = base_solve(problem, solver, **kwargs)
            info["status"] = pulp.LpStatus.get(problem.status, str(problem.status))
            info["seconds"] = round(time.time() - started, 1)
            return status

        pulp.PULP_CBC_CMD = OneThread
        pulp.LpProblem.solve = solve

    def _wrap_planner(self, plan) -> None:
        harness = self
        run, rounded, write = plan.ModelOptimiser.run, plan._apply_rounded_quantity, plan.write_recommendations
        status, load = plan._write_plan_status, plan.load_data_from_supabase

        def keep_loaded(*args, **kwargs):
            data = load(*args, **kwargs)
            harness.kept = harness.bits(data["recipes"]["Recipe_Code"])
            return data

        def run_once(model, *args, **kwargs):
            result = run(model, *args, **kwargs)
            if harness.mode == "fingerprint":  # no solve was reached: nothing to choose from
                summary = result.get("weekly_optimization_summary") if isinstance(result, dict) else result
                harness.no_solve = str((summary or {}).get("status") if isinstance(summary, dict) else summary)
                raise _Captured()
            return result

        def keep_solver_menu(menu, *args, **kwargs):
            harness.solver_menu = _menu_rows(menu)
            return rounded(menu, *args, **kwargs)

        def keep_written(*args, **kwargs):
            harness.final_menu = _menu_rows(kwargs.get("weekly_menu"))
            return write(*args, **kwargs)

        def keep_status(onboarding_id, text, plan_id=None):
            harness.statuses.append(str(text))
            return status(onboarding_id, text, plan_id=plan_id)

        plan.ModelOptimiser.run = run_once
        plan._apply_rounded_quantity = keep_solver_menu
        plan.write_recommendations = keep_written
        plan._write_plan_status = keep_status
        plan.load_data_from_supabase = keep_loaded

    def bits(self, codes) -> str:
        """A set of recipe codes as a hex bit mask over recipe_codes(catalogue)."""
        mask = 0
        for code in codes:
            index = self.position.get(str(code).strip().upper())
            if index is not None:
                mask |= 1 << index
        return format(mask, "x")

    def _swap_kept(self, user: str) -> str:
        """The recipes a swap could offer this person, or the error it raised."""
        try:
            eligible = self.swaps._fetch_eligible_codes(self.db, user)
        except Exception as exc:
            return f"refused: {type(exc).__name__}: {exc}"[:200]
        return self.bits(eligible)

    # -- one person ---------------------------------------------------------
    def run(self, scenario: dict, mode: str = "fingerprint") -> dict:
        self.mode = mode
        self.captures, self.statuses = [], []
        self.no_solve = self.solver_menu = self.final_menu = self.kept = None
        self.db = self.Database(self.catalogue, scenario["tables"], broken=scenario.get("broken", ()))
        self.supabase._client = None
        user, onboarding = scenario["user_id"], scenario.get("onboarding_id")
        result = {"id": scenario["id"], "mode": mode}
        started = time.time()
        sink, saved = io.StringIO(), sys.stdout
        sys.stdout = sink  # the planner prints a great deal
        try:
            profile = self.profiles.build_profile(user, onboarding_id=onboarding)
            if profile is None:
                result["outcome"] = "no_profile"
                return result
            result["profile"] = {k: profile.get(k) for k in ("diet_type", "non_veg_types", "bmi", "age", "weight")}
            # for asking "which limit makes this infeasible?": the planner reads these from the profile
            profile.update(scenario.get("profile_extra") or {})
            if mode == "swap":
                result["swap_kept"] = self._swap_kept(user)
                result["outcome"] = "swap"
                return result
            request = self.request_class(week_no=scenario.get("week_no", 1), onboarding_id=onboarding)
            try:
                self.plan._run_plan_background(user, request, profile, start_date=PLAN_START)
            except _Captured:
                pass
            result["outcome"] = self._outcome()
            result["swap_kept"] = self._swap_kept(user)
        except Exception as exc:
            result["outcome"] = "crashed"
            result["error"] = f"{type(exc).__name__}: {exc}"[:400]
            result["trace"] = traceback.format_exc()[-1500:]
        finally:
            sys.stdout = saved
            result["seconds"] = round(time.time() - started, 2)
            result["statuses"] = self.statuses
            if self.captures:
                first = self.captures[0]
                result["problem"] = {k: first[k] for k in ("canonical", "strict", "pool", "caps", "size", "egg")}
                result["attempts"] = [
                    {k: c.get(k) for k in ("status", "seconds", "canonical", "caps", "size")} for c in self.captures]
                result["last_pool"] = self.captures[-1]["pool"]
                result["last_caps"] = self.captures[-1]["caps"]
            result["solver_menu"] = self.solver_menu
            result["final_menu"] = self.final_menu
            result["kept"] = self.kept
        return result

    def _outcome(self) -> str:
        errors = [s for s in self.statuses if s.startswith("error")]
        if self.final_menu is not None and any(s.startswith("ok:") for s in self.statuses):
            return "planned"
        if errors:
            return "refused"
        if self.mode == "fingerprint":
            return "captured" if self.captures else f"no_solve:{self.no_solve}"
        return "no_plan"


def _menu_rows(menu) -> list:
    if menu is None or getattr(menu, "empty", True):
        return []
    rows = []
    for r in menu.to_dict("records"):
        rows.append({
            "Day": int(r.get("Day")), "Meal_Time": str(r.get("Meal_Time")), "Dish_Type": str(r.get("Dish_Type")),
            "Recipe_Code": str(r.get("Recipe_Code")), "Serving": _number(r.get("Serving")),
            "GL": _number(r.get("GL")), "kcal": _number(r.get("Energy_ENERC_Kcal")),
            "protein": _number(r.get("Protein_PROTCNT_g")),
        })
    return rows


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else round(number, 6)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, default=str, separators=(",", ":")).encode()).hexdigest()[:20]


def _plain(value):
    try:
        return round(float(value), 6)
    except (TypeError, ValueError):
        if isinstance(value, dict):
            return {str(k): _plain(v) for k, v in value.items()}
        return None


def fingerprint(problem, run_lp_locals: dict) -> dict:
    """Two hashes of one optimisation problem.

    strict     variables and constraints exactly as built, in order
    canonical  variables renamed by (meal, role, recipe, combination) and
               constraints sorted, so a change of row order alone does not show
    """
    candidates = run_lp_locals.get("candidates")
    keys = {}
    if candidates is not None:
        for index, row in zip(candidates.index, candidates.to_dict("records")):
            keys[int(index)] = "|".join(str(row.get(c)) for c in
                                        ("Meal_Time", "Dish_Type", "Recipe_Code", "Preference_Row_ID"))
    pattern = re.compile(r"^([xy])_d(\d+)_r(\d+)$")
    renamed = {}

    def name_of(variable):
        name = variable.name
        if name not in renamed:
            match = pattern.match(name)
            renamed[name] = f"{match[1]}_d{match[2]}_{keys.get(int(match[3]), match[3])}" if match else name
        return renamed[name]

    def terms(expression, rename):
        return [(rename(v), round(float(c), 9)) for v, c in expression.items()]

    def plain_name(variable):
        return variable.name

    out = {}
    objective = problem.objective
    constraints = list(problem.constraints.values())
    variables = problem.variables()
    for label, rename, order in (("strict", plain_name, list), ("canonical", name_of, sorted)):
        body = [
            order(terms(objective, rename)),
            order([(order(terms(c, rename)), int(c.sense), round(float(c.constant), 9)) for c in constraints]),
            order([(rename(v), v.lowBound, v.upBound, v.cat) for v in variables]),
        ]
        if label == "strict":
            body.append([keys[i] for i in keys])
        out[label] = _digest(body)
    out["pool"] = sorted({k.rsplit("|", 1)[0] for k in keys.values()})
    out["size"] = [len(variables), len(constraints), len(keys)]
    names = ("effective_per_meal_gl_cap", "per_meal_gl_cap_by_slot", "effective_per_day_gl_cap",
             "eff_daily", "band_lo", "band_hi")
    caps = {n: _plain(run_lp_locals.get(n)) for n in names}
    profile = run_lp_locals.get("profile") or {}
    caps["profile_overrides"] = sorted(k for k in profile if str(k).startswith("_"))
    caps["weight"] = _plain(profile.get("weight"))
    out["caps"] = caps
    out["egg"] = _egg_state(candidates, run_lp_locals)
    return out


def _egg_state(candidates, run_lp_locals: dict) -> dict:
    """Whether the hand-written egg rules had anything to act on, as run_lp saw it."""
    is_egg = run_lp_locals.get("is_egg")
    if candidates is None or is_egg is None:
        return {}
    meals = candidates.loc[is_egg, "Meal_Time"].astype(str).str.strip().str.title()
    return {
        "candidates": int(is_egg.sum()), "breakfast": int((meals == "Breakfast").sum()),
        "boiled": len(run_lp_locals.get("boiled_egg_ids") or ()),
        "egg_is_a_chosen_type": "egg" in (run_lp_locals.get("selected_types") or set()),
        "flags": [name for name in ("egg_every_day_hard", "egg_every_day_breakfast_hard", "boiled_egg_daily_hard")
                  if run_lp_locals.get(name)],
        "recall_mandate": sorted(run_lp_locals.get("egg_mandate_mealtimes") or []),
    }


def recipe_codes(catalogue: dict) -> list[str]:
    return sorted({str(r["Recipe_Code"]).strip().upper() for r in catalogue["Recipe"]})


def codes_in(mask: str, codes: list[str]) -> list[str]:
    number = int(mask, 16)
    return [code for i, code in enumerate(codes) if number >> i & 1]
