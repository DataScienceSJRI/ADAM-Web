"""Made-up participants, in combinations. No real person's data goes in here.

The same seed, catalogue and tree give the same list. Groups:

  core     every diet word x every allergy, over several menus
  meat     non-veg types x non-veg days
  body     sex, age, BMI, activity, portion answers and plan week
  recall   diet-recall histories with second and third dishes
  taste    likes and dislikes, from both places they are stored
  override the accounts that routers/plan.py treats by hand
  fault    a lookup that fails
  random   any mixture of the above
"""
from __future__ import annotations

import ast
import datetime
import itertools
import random
import re
from pathlib import Path

from runner import TODAY

# What the app offers, what the web offers, older spellings, and words nobody offers.
DIETS = ["Veg", "Non Veg", "Vegan", "Eggatarian", "Eggtarian", "Ovo veg", "Ovo Veg",
         "Vegetarian", "Pescatarian", "", None]

# meal -> role -> subcategory codes, as onboarding saves them
MENUS = {
    "south": {
        "Breakfast": {"Main": ["A1A", "A1B", "A1E", "A1H"], "Side": ["B1B"], "Beverage": ["H5B"]},
        "Lunch": {"Main": ["E2A", "C1A"], "Side": ["D2A", "G2A"], "Beverage": ["H1A"]},
        "Dinner": {"Main": ["C1A", "E2A"], "Side": ["D2B"]},
        "Snacks": {"Snacks": ["G2S", "G2B", "G2I"]},
    },
    "north": {
        "Breakfast": {"Main": ["A1C", "A1H", "G1C"], "Beverage": ["H5B"]},
        "Lunch": {"Main": ["C1A", "E3B"], "Side": ["D2A", "H1B"]},
        "Dinner": {"Main": ["C1A", "C1B"], "Side": ["D2B"]},
        "Snacks": {"Snacks": ["G2A", "G2S"]},
    },
    "millet": {
        "Breakfast": {"Main": ["L1B", "A1A"], "Side": ["G2S"]},
        "Lunch": {"Main": ["E2A", "E2G"], "Side": ["D2C"]},
        "Dinner": {"Main": ["E2A", "C1B"], "Side": ["D2A"]},
        "Snacks": {"Snacks": ["G2B"]},
    },
    "egg": {
        "Breakfast": {"Main": ["G1C", "A1A"], "Side": ["G2T"], "Beverage": ["H5B"]},
        "Lunch": {"Main": ["E2A", "C1A"], "Side": ["D2D"]},
        "Dinner": {"Main": ["C1A", "E2A"], "Side": ["D1D"]},
        "Snacks": {"Snacks": ["G2S"]},
    },
    "meat": {
        "Breakfast": {"Main": ["A1A", "A1B"], "Side": ["G2T"]},
        "Lunch": {"Main": ["E2A", "E1D"], "Side": ["D2E", "D2F"]},
        "Dinner": {"Main": ["C1A", "E2A"], "Side": ["D2E"]},
        "Snacks": {"Snacks": ["G2S", "G2I"]},
    },
}

# What the person is allergic to -> how the ingredient is named in the catalogue
ALLERGENS = {
    "none": None,
    "peanut": r"\b(ground ?nut|pea ?nut)s?\b",
    "cashew": r"\bcashew",
    "egg": r"^(whole )?egg\b|\begg,|\beggs?\b(?!.?plant)",
    "milk": r"^milk\b|\bmilk, (whole|cow|toned|buffalo)",
    "paneer": r"\bpaneer\b",
    "wheat": r"\batta\b|wheat flour|flour, wheat",
    "fish": r"^fish\b|\bfish,",
}
# Codes real people have picked that are meat they will not eat
MEAT_PICKS = {"beef": ["O025", "O026", "O027"], "pork": ["O048", "O049", "O050"]}

NONVEG_TYPES = [None, ["Chicken"], ["Egg"], ["Fish", "Egg"], ["Chicken", "Fish", "Goat", "Egg"], ["Pork", "Beef"]]
NONVEG_DAYS = [None, ["Wed", "Fri", "Sat", "Sun"], ["Sun"], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]]

SEXES = [("Male", 170), ("Female", 156)]
AGES = [28, 55, 66]
BMIS = [21.0, 24.0, 29.0]
ACTIVITIES = ["Sedentary", "Lightly Active", "Moderately Active", "Very Active"]
PORTIONS = {
    "none": None,
    "small": {"dosa": "2", "chapati": "2", "rice_cups": "1 cup", "dal_sambar_curry_cups": "1/2 cup"},
    "medium": {"dosa": "3", "chapati": "3", "rice_cups": "1 1/2 cups", "dal_sambar_curry_cups": "1 cup"},
    "large": {"dosa": "4", "chapati": "4", "rice_cups": "2 cups", "dal_sambar_curry_cups": "2 cups or more"},
}
WEEKS = [1, 2, 3]
RECALLS = ["none", "thali", "egg_daily", "thali_long", "one_off"]
TASTES = ["none", "dislike_app", "dislike_web", "dislike_combo", "like", "no_millets"]

# A recall day: meal -> the subcategories eaten together (main first)
RECALL_DAYS = {
    "thali": {"breakfast": [["A1A", "B1A", "H5B"], ["A1B", "F2B", "B1B"]],
              "lunch": [["E2A", "F2B", "D2A"], ["C1A", "D1C", "D2B"], ["E2A", "F2A", "G2A"]],
              "dinner": [["C1A", "D1B", "H1B"], ["E2A", "F2C", "D2A"]]},
    "egg_daily": {"breakfast": [["G1C", "G2T", "H5B"], ["A1A", "G2T"]],
                  "lunch": [["E2A", "F2B", "D2D"]],
                  "dinner": [["C1A", "D1D"]]},
    "one_off": {"breakfast": [["A1H", "H5A"]], "lunch": [["E3A", "F3B", "G2S"]], "dinner": [["E3B", "H1C"]]},
}
RECALL_DAYS["thali_long"] = RECALL_DAYS["thali"]


class Catalogue:
    """The few facts about the food tables that building people needs."""

    def __init__(self, tables: dict):
        approved = {r["Recipe_Code"] for r in tables["Rec_ADAM_yes_no"] if str(r.get("ADAM_Recipes")) == "1"}
        self.by_subcategory: dict[str, list] = {}
        for row in sorted(tables["RecipeTagging"], key=lambda r: str(r.get("Recipe_Code"))):
            code = row.get("Recipe_Code")
            if code in approved:
                self.by_subcategory.setdefault(str(row.get("Subcategories")).strip(), []).append(code)

        # Codes a picker can save as a food code; anything else is an old ingredient id.
        self.food_codes = {str(r.get("Food_Code") or "").strip().upper() for r in tables["Recipes_ingredient"]}
        self.food_codes |= {str(r.get("Food_code") or "").strip().upper() for r in tables["IFCT_USDA"]}
        self.food_codes.discard("")

        # For each allergen, the code saved by each of the two ways of picking it.
        self.allergy_codes: dict[str, dict] = {}
        ingredients = sorted(tables["Recipes_ingredient"], key=lambda r: (str(r.get("Food_Code")), str(r.get("Ing_Id"))))
        for family, pattern in ALLERGENS.items():
            if pattern is None:
                continue
            counts: dict = {}
            for row in ingredients:
                if re.search(pattern, str(row.get("Ingredients") or ""), re.I):
                    key = (row.get("Food_Code"), row.get("Ing_Id"))
                    counts[key] = counts.get(key, 0) + 1
            if not counts:
                continue
            ranked = sorted(counts, key=lambda k: (-counts[k], str(k)))
            food = next((f for f, _ in ranked if f and re.match(r"^[A-Z]+\d+$", str(f))), None)
            number = next((i for _, i in ranked if i), None)
            self.allergy_codes[family] = {"food_code": food, "ing_id": number}


def override_ids(tree_backend: Path) -> list[str]:
    """The participant ids routers/plan.py has hand-written rules for."""
    source = (tree_backend / "routers" / "plan.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "USER_OVERRIDES" for t in node.targets):
            return sorted(ast.literal_eval(node.value))
    return []


def overrides(tree_backend: Path) -> dict:
    source = (tree_backend / "routers" / "plan.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "USER_OVERRIDES" for t in node.targets):
            return ast.literal_eval(node.value)
    return {}


def _ingredient_ids_only(codes, food_codes) -> bool:
    return bool(codes) and not any(str(c).strip().upper() in food_codes for c in codes)


class Builder:
    def __init__(self, catalogue: Catalogue, seed: int = 7):
        self.catalogue = catalogue
        self.seed = seed

    def person(self, name: str, **choices) -> dict:
        c = dict(diet="Veg", restrictions=None, menu="south", allergy="none", allergy_form="food_code", nonveg_types=None,
                 nonveg_days=None, sex=0, age=1, bmi=1, activity=0, portion="none", week=1, recall="none",
                 taste="none", override=None, broken=())
        c.update(choices)
        rng = random.Random(f"{self.seed}:{name}")
        user = c["override"] or f"SYN_{name}"
        onboarding = "00000000-0000-4000-8000-" + f"{rng.getrandbits(48):012x}"
        stamp = "2026-12-01T09:00:00+00:00"
        gender, height = SEXES[c["sex"]]
        weight = round(BMIS[c["bmi"]] * (height / 100) ** 2, 1)

        allergy_codes = []
        if c["allergy"] in MEAT_PICKS:
            allergy_codes = MEAT_PICKS[c["allergy"]]
        elif c["allergy"] != "none":
            code = self.catalogue.allergy_codes.get(c["allergy"], {}).get(c["allergy_form"])
            allergy_codes = [str(code)] if code else []

        health = {"allergy_food_codes": allergy_codes}
        if c["taste"] == "no_millets":
            health["millets_preferred"] = False

        preferences = []
        for meal, roles in MENUS[c["menu"]].items():
            for role, codes in roles.items():
                for code in codes:
                    preferences.append({"id": len(preferences) + 1, "created_at": stamp, "meal_time": meal,
                                        "dish_type": role, "sub_category": code, "user_id": user,
                                        "Reaction": "liked", "onboarding_id": onboarding})

        tables = {
            "BE_Basic_Details": [{"id": 1, "created_at": stamp, "user_id": user, "onboarding_id": onboarding,
                                  "Age": AGES[c["age"]], "Gender": gender, "Weight": weight, "Height": float(height),
                                  "Hba1c": 6.8, "Activity_levels": ACTIVITIES[c["activity"]]}],
            "BE_Preference_onboarding_details": [{
                "id": 1, "created_at": stamp, "user_id": user, "onboarding_id": onboarding,
                "dietary_type": c["diet"], "diet_restrictions": c["restrictions"], "health_details": health,
                "non_veg_types": c["nonveg_types"], "non_veg_days": c["nonveg_days"],
                "breakfast_time": "1970-01-01T08:00:00+00:00", "lunch_time": "1970-01-01T13:00:00+00:00",
                "dinner_time": "1970-01-01T20:00:00", "step_count": 5000}],
            "BE_Preference_onboarding": preferences,
            "BE_Onboarding_Sessions": [{"onboarding_id": onboarding, "user_id": user, "plan_status": None,
                                        "plan_id": None, "next_plan_job_id": None, "updated_at": stamp}],
            "UserRoles": [{"user_id": user, "role": "participant", "participant_id": user, "is_active": True}],
            "Usual_Portion_Size_Answers": (
                [{"user_id": user, "created_at": stamp, **PORTIONS[c["portion"]]}] if PORTIONS[c["portion"]] else []),
            "DietRecall": self._recall(c["recall"], user, rng),
            "Recommendation": [], "Recipes_LU": [],
        }
        disliked, liked = self._tastes(c, tables, user, rng)
        meta = {k: c[k] for k in ("diet", "menu", "allergy", "allergy_form", "nonveg_types", "nonveg_days",
                                  "recall", "taste", "portion", "week", "override")}
        meta.update(allergy_codes=allergy_codes, disliked=disliked, liked=liked, broken=list(c["broken"]),
                    allergy_ing_only=_ingredient_ids_only(allergy_codes, self.catalogue.food_codes),
                    restrictions_only=bool(c["restrictions"] and not c["diet"]))
        return {"id": name, "user_id": user, "onboarding_id": onboarding, "week_no": c["week"],
                "tables": tables, "broken": list(c["broken"]), "meta": meta}

    def _pick(self, subcategory: str, rng, choices: int = 3):
        codes = self.catalogue.by_subcategory.get(subcategory) or []
        return rng.choice(codes[:choices]) if codes else None

    def _recall(self, kind: str, user: str, rng) -> list:
        if kind == "none":
            return []
        days = {"one_off": 1, "thali_long": 28}.get(kind, 12)
        rows = []
        for back in range(1, days + 1):
            date = (TODAY - datetime.timedelta(days=back)).isoformat()
            for slot, sittings in RECALL_DAYS[kind].items():
                for subcategory in sittings[back % len(sittings)]:
                    code = self._pick(subcategory, rng, choices=2)
                    if code:
                        rows.append({"ID": len(rows) + 1, "user_id": user, "Date": date, "meal_slot": slot,
                                     "Food_Name_desc": code, "Food_Qty": 1.0, "Energy_Kcal": 200.0,
                                     "plan_id": None, "did_eat_as_planned": False, "GL": 10.0,
                                     "created_at": date + "T12:00:00+00:00"})
        return rows

    def _tastes(self, c: dict, tables: dict, user: str, rng) -> tuple:
        kind = c["taste"]
        if kind in ("none", "no_millets"):
            return [], []
        wanted = [code for roles in MENUS[c["menu"]].values() for codes in roles.values() for code in codes]
        codes = sorted({code for code in (self._pick(s, rng) for s in wanted) if code})
        picked = rng.sample(codes, min(4, len(codes)))
        if kind == "dislike_web":
            tables["Recipes_LU"] = [{"Pkey": i, "UID": user, "Recipe_Code": code, "Interaction": "U"}
                                    for i, code in enumerate(picked)]
            return picked, []
        if kind == "like":
            tables["Recipes_LU"] = [{"Pkey": i, "UID": user, "Recipe_Code": code, "Interaction": "L"}
                                    for i, code in enumerate(picked)]
            return [], picked
        column = "Combo_Reaction" if kind == "dislike_combo" else "Reaction"
        tables["Recommendation"] = [{
            "Pkey": i, "user_id": user, "Food_Name_desc": code, column: "dislike", "Date": "2026-12-01",
            "Timings": "Lunch", "plan_id": "old", "WeekNo": 0} for i, code in enumerate(picked)]
        return picked, []


def build(catalogue_tables: dict, tree_backend: Path, random_count: int = 1500, seed: int = 7) -> list[dict]:
    builder = Builder(Catalogue(catalogue_tables), seed)
    rng = random.Random(seed)
    people: list[dict] = []

    def add(group: str, **choices):
        people.append(builder.person(f"{group}{len(people):05d}", **choices))

    menus = list(MENUS)
    allergies = [a for a in ALLERGENS] + list(MEAT_PICKS)
    for diet, allergy in itertools.product(DIETS, allergies):
        for form in (("food_code",) if allergy == "none" or allergy in MEAT_PICKS else ("food_code", "ing_id")):
            for menu in ("south", "north", "egg"):
                add("core", diet=diet, allergy=allergy, allergy_form=form, menu=menu, week=3)

    for types, days, menu in itertools.product(NONVEG_TYPES, NONVEG_DAYS, ("meat", "egg")):
        add("meat", diet="Non Veg", nonveg_types=types, nonveg_days=days, menu=menu, week=3)

    for sex, age, bmi, activity, portion, week in itertools.product(
            range(2), range(3), range(3), range(4), ("none", "small", "medium"), WEEKS):
        add("body", sex=sex, age=age, bmi=bmi, activity=activity, portion=portion, week=week,
            menu=menus[len(people) % 3], diet=("Veg", "Non Veg", "Eggatarian")[len(people) % 7 % 3])

    for recall, diet, menu, week in itertools.product(
            RECALLS[1:], ("Veg", "Non Veg", "Eggatarian", "Eggtarian", "Vegan"), menus, (1, 3)):
        add("recall", recall=recall, diet=diet, menu=menu, week=week,
            nonveg_types=["Chicken", "Egg"] if diet == "Non Veg" else None)

    for taste, diet, menu, recall in itertools.product(TASTES[1:], ("Veg", "Non Veg"), menus, ("none", "thali")):
        add("taste", taste=taste, diet=diet, menu=menu, recall=recall, week=3)

    for override, types, days, portion, week, recall, menu in itertools.product(
            override_ids(tree_backend), (None, ["Egg"], ["Chicken", "Egg"]),
            (None, ["Wed", "Fri", "Sat", "Sun"]), ("none", "small"), WEEKS, ("none", "egg_daily"), ("egg", "meat")):
        add("override", override=override, diet="Non Veg" if types != ["Egg"] else "Eggatarian",
            nonveg_types=types, nonveg_days=days, portion=portion, week=week, recall=recall, menu=menu,
            sex=0, age=0, bmi=1)

    for table, diet, allergy, taste in itertools.product(
            ("Recipes_ingredient", "BE_Preference_onboarding_details", "Recipes_LU", "Recommendation",
             "RecipeTagging", "Nonveg_Options"),
            ("Veg", "Non Veg", "Vegan"), ("none", "peanut"), ("none", "dislike_web", "dislike_app")):
        add("fault", diet=diet, allergy=allergy, taste=taste, week=3, broken=(table,),
            nonveg_types=["Chicken"] if diet == "Non Veg" else None)

    # Rows from before dietary_type existed: the diet, if any, is in diet_restrictions.
    for diet, older, menu in itertools.product(
            ("", None), ("Veg", "Vegan", "Non Veg", "Eggatarian", "Gluten free"), ("south", "egg")):
        add("oldcolumn", diet=diet, restrictions=older, menu=menu, week=3)

    for _ in range(random_count):
        diet = rng.choice(DIETS[:8] + ["Veg", "Non Veg"] * 3)
        allergy = rng.choice(["none"] * 6 + allergies)
        add("random", diet=diet, allergy=allergy, allergy_form=rng.choice(("food_code", "ing_id")),
            menu=rng.choice(menus), nonveg_types=rng.choice(NONVEG_TYPES) if diet == "Non Veg" else None,
            nonveg_days=rng.choice(NONVEG_DAYS) if diet == "Non Veg" else None, sex=rng.randrange(2),
            age=rng.randrange(3), bmi=rng.randrange(3), activity=rng.randrange(4),
            portion=rng.choice(list(PORTIONS)), week=rng.choice(WEEKS), recall=rng.choice(RECALLS),
            taste=rng.choice(["none"] * 4 + TASTES))
    return people


def from_export(people_tables: dict, food_codes: set, handmade: list) -> list[dict]:
    """Every account in people.pkl that has a finished onboarding, weeks 1 to 3.

    meta["participant"] tells study participants (participant id "A...") from the
    other accounts. Runs where the dump is. Ids are positions, not names."""
    sessions: dict = {}
    for row in people_tables["BE_Onboarding_Sessions"]:
        sessions.setdefault(row["user_id"], []).append(row)
    with_preferences = {r["onboarding_id"] for r in people_tables["BE_Preference_onboarding"]}
    basics = {r["user_id"] for r in people_tables["BE_Basic_Details"]}
    real = {r["user_id"] for r in people_tables["UserRoles"]
            if r.get("role") == "participant" and str(r.get("participant_id") or "").upper().startswith("A")}

    def own(table: str, key: str, user: str) -> list:
        return [r for r in people_tables[table] if str(r.get(key) or "").strip() == user]

    out = []
    for number, user in enumerate(sorted(basics & set(sessions))):
        usable = [s for s in sessions[user] if s["onboarding_id"] in with_preferences]
        if not usable:
            continue
        latest = max(usable, key=lambda s: str(s.get("created_at") or ""))
        tables = {
            name: own(name, "UID" if name == "Recipes_LU" else "user_id", user)
            for name in ("BE_Basic_Details", "BE_Preference_onboarding_details", "BE_Preference_onboarding",
                         "DietRecall", "Recommendation", "Recipes_LU", "Usual_Portion_Size_Answers", "UserRoles")}
        tables["BE_Onboarding_Sessions"] = [dict(latest, plan_status=None)]
        onboarding = latest["onboarding_id"]
        details = [r for r in tables["BE_Preference_onboarding_details"] if r.get("onboarding_id") == onboarding]
        details = details or tables["BE_Preference_onboarding_details"]
        newest = max(details, key=lambda r: str(r.get("created_at") or ""), default={})
        codes = set()
        for row in details:
            health = row.get("health_details")
            if isinstance(health, dict):
                codes.update(str(c).strip() for c in health.get("allergy_food_codes") or [] if c is not None)
        disliked = sorted(
            {str(r["Recipe_Code"]).upper() for r in tables["Recipes_LU"] if r.get("Interaction") == "U"}
            | {str(r["Food_Name_desc"]).upper() for r in tables["Recommendation"]
               if "dislike" in (r.get("Reaction"), r.get("Combo_Reaction")) and r.get("Food_Name_desc")})
        meta = {"diet": newest.get("dietary_type"), "nonveg_types": newest.get("non_veg_types"),
                "nonveg_days": newest.get("non_veg_days"), "allergy": "real" if codes else "none",
                "allergy_codes": sorted(codes), "disliked": disliked, "liked": [], "broken": [],
                "allergy_ing_only": _ingredient_ids_only(codes, food_codes),
                "restrictions_only": bool(newest.get("diet_restrictions") and not newest.get("dietary_type")),
                "override": user if user in handmade else None, "participant": user in real}
        for week in (1, 2, 3):
            label = f"real{number:04d}-w{week}"
            out.append({"id": label, "user_id": user, "onboarding_id": onboarding, "week_no": week,
                        "tables": tables, "broken": [], "meta": meta})
    return out
