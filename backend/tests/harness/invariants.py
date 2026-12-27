"""What a plan must obey, judged without the code under test.

Food is judged by what it is called (ingredient, recipe and subcategory names),
never by calling services/*, so a filter cannot vouch for itself. Name matching
is blunt: a hit in the ingredient list is "strong", a hit only in the recipe's
own name is "possible" and wants a human look.
"""
from __future__ import annotations

import re
from collections import defaultdict

# family -> (what counts, phrases removed first so they do not count)
FAMILIES = {
    "peanut": (r"\b(pea ?nuts?|ground ?nuts?)\b", r"\b(pea|ground) ?nut oil\b"),
    "cashew": (r"\bcashew", None),
    "egg": (r"\beggs?\b|\bomel|\bmayonnaise", r"\begg ?(plant|fruit)s?\b|\begg[- ]?(less|free)\b|\begg substitute\b"),
    "dairy": (r"\b(milk|curds?|yogh?urt|paneer|cheese|butter|ghee|cream|buttermilk|khoa|khoya|whey|lassi|dahi)\b",
              r"\b(coconut|soy|soya|almond|rice|oat|cashew|bean)[ -]?(milk|cream|yogh?urt|curd|cheese|butter)\b"
              r"|\bmilk, (coconut|soy|almond|rice|oat)\b|\b(pea ?nut|cocoa|apple|seed|nut|shea|sesame|sunflower) butter\b"
              r"|\bbutter ?(nut|bean|fish|head)\w*|\bcream of (tartar|wheat|rice|tomato)\b|\bcream[- ]style\b"
              r"|\bcustard apple\b|\bcream cracker|\b(non|no)[- ]?dairy\b|\bbean curd\b"),
    "paneer": (r"\bpaneer\b", None),
    "wheat": (r"\b(wheat|atta|maida|semolina|sooji|suji|rava|dalia|vermicelli|seviyan|bread|pasta|macaroni|spaghetti|noodles?)\b",
              r"\bbuck ?wheat\b|\b(rice|ragi|millet|corn|gluten[- ]free|glass|idli)[ -](rava|noodles?|vermicelli|flour|bread|pasta)\b"
              r"|\bbread ?fruit\b|\bsweet ?breads?\b"
              r"|\b(makk?i|jowar|bajra|ragi|rice|corn|besan|gram)( ka| ki)? (atta|rava|sooji|flour)\b"),
    "fish": (r"\bfish\b|\b(sardine|mackerel|salmon|tuna|pomfret|anchov\w*|hilsa|rohu|catla|tilapia|cod)s?\b", r"\bfish ?mint\b"),
    "shellfish": (r"\b(prawn|shrimp|crab|lobster|mussel|clam|oyster|squid|crayfish)s?\b", r"\boyster mushrooms?\b|\bcrab ?apples?\b"),
    "chicken": (r"\bchicken\b", r"\bchicken[- ]?(pea|fat free)\w*"),
    "beef": (r"\b(beef|veal)\b", r"\bbeef ?steak (tomato|mushroom)\w*"),
    "pork": (r"\b(pork|bacon|ham|sausages?|pepperoni|salami)\b",
             r"\b(turkey|chicken|beef|vegetarian|meatless) (bacon|ham|sausages?|salami|pepperoni)\b|\bbacon bits, meatless\b"),
    "goat": (r"\b(mutton|goat)\b", r"\bgoat('s)? (milk|cheese)\b"),
    "sheep": (r"\b(sheep|lamb)\b", r"\blamb'?s? ?(quarters|lettuce|ear)\w*"),
    "poultry": (r"\b(turkey|duck|quail)\b", r"\bduck ?weed\b"),
    "honey": (r"\bhoney\b", r"\bhoney ?(dew|suckle)\b"),
    "gelatin": (r"\bgelatine?s?\b", None),
    "meat": (r"\bmeat\b", r"\bmeatless\b|\bmeat (substitute|tenderi\w+|analog\w*)\b|\b(coconut|nut|crab) ?meat\b|\bsoy\w* meat\b|\bgrated meat and water\b"),
}
MEATS = ("chicken", "beef", "pork", "goat", "sheep", "poultry", "meat")
FLESH = MEATS + ("fish", "shellfish")
# non-veg types as the app saves them -> families they permit
TYPES = {"chicken": {"chicken"}, "beef": {"beef"}, "pork": {"pork"}, "fish": {"fish", "shellfish"},
         "goat": {"goat"}, "mutton": {"goat", "sheep"}, "sheep": {"sheep"}, "egg": {"egg"}}

STAPLE = (r"dosa|idli|paratha|upma|cheela|steamed dumpling|\bpoha\b|\bbuns\b|chapati|\broti|\bpuri\b|"
          r"\brice\b|kichdi|khichdi|\bcereals?\b(?! bars)|porridge|ragi ball|sandwich|\bbreads?\b|^rolls$|"
          r"noodle|\bpasta\b|pizza|burger|pancake|bagel|croissant|burrito")

MAIN_MEALS = ("Breakfast", "Lunch", "Dinner")
COMPANIONS = ("Main 2", "Main 3", "Optional")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def diet_of(word) -> str:
    text = str(word or "").strip().lower()
    if not text:
        return "none"
    if "vegan" in text:
        return "vegan"
    if "egg" in text or "ovo" in text:
        return "egg"
    if "non" in text:
        return "non-veg"
    if "veg" in text:
        return "veg"
    return "unknown"


class Oracle:
    def __init__(self, catalogue: dict, codes: list):
        self.all_codes = codes  # the order behind the "kept" bit masks
        self.approved = {_key(r["Recipe_Code"]) for r in catalogue["Rec_ADAM_yes_no"]
                         if str(r.get("ADAM_Recipes")) == "1"}
        self.food_names: dict = defaultdict(set)
        self.id_names: dict = defaultdict(set)
        self.names: dict = defaultdict(list)
        self.ingredients: dict = defaultdict(list)
        self.codes: dict = defaultdict(set)
        self.subcategory: dict = {}
        title = {str(r.get("Code")).strip(): str(r.get("SubCategory") or "") for r in catalogue["SubCategory"]}
        for r in catalogue["Recipe"]:
            self.names[_key(r["Recipe_Code"])].append(str(r.get("Recipe_Name") or ""))
        for r in catalogue["RecipeTagging"]:
            code = _key(r["Recipe_Code"])
            self.names[code].append(str(r.get("Recipe Name") or ""))
            self.subcategory[code] = title.get(str(r.get("Subcategories") or "").strip(), "")
        for r in catalogue["Recipes_ingredient"]:
            code = _key(r["Recipe_Code"])
            said = [str(r.get(c) or "") for c in ("Ingredients", "IFCT_ING_NAME", "Ingredients_name_Matched(Matching)")]
            self.ingredients[code].extend(said)
            for column, table in (("Ing_Id", self.id_names), ("Food_Code", self.food_names)):
                value = str(r.get(column) or "").strip().upper()
                if value:
                    self.codes[code].add(value)
                    table[value].update(s.lower() for s in said[:2] if s)
        for r in catalogue.get("IFCT_USDA", []):
            value = str(r.get("Food_code") or "").strip().upper()
            if value and r.get("Food_name"):
                self.food_names[value].add(str(r["Food_name"]).lower())
        self._seen: dict = {}

    def contains(self, code: str, family: str):
        """"strong", "possible" or None."""
        key = (code, family)
        if key not in self._seen:
            code = _key(code)
            found = None
            if any(_says(text, family) for text in self.ingredients.get(code, ())):
                found = "strong"
            elif any(_says(text, family) for text in self.names.get(code, ())):
                found = "possible"
            self._seen[key] = found
        return self._seen[key]

    def families_of_pick(self, picked: str) -> set:
        """What a saved allergy code stands for. A food code means every family its
        names speak of; an old ingredient id, which sits on unrelated foods in
        places, only what all its names agree on."""
        picked = str(picked).strip().upper()
        families = [f for f in FAMILIES if f not in ("paneer", "meat", "honey")]
        if picked in self.food_names:
            return {f for f in families if any(_says(n, f) for n in self.food_names[picked])}
        names = self.id_names.get(picked, set())
        return {f for f in families if names and all(_says(n, f) for n in names)}


def _key(code) -> str:
    return str(code or "").strip().upper()


def _says(text: str, family: str) -> bool:
    include, exclude = FAMILIES[family]
    text = text.lower()
    if exclude:
        text = re.sub(exclude, " ", text)
    return re.search(include, text) is not None


def forbidden(oracle: Oracle, meta: dict, code: str) -> list:
    """Why this recipe must not reach this person: (check, detail, strength)."""
    out = []
    code = _key(code)
    diet = diet_of(meta.get("diet"))
    banned: dict = {}
    if diet == "veg":
        banned = {f: "diet" for f in FLESH + ("egg",)}
    elif diet == "vegan":
        banned = {f: "diet" for f in FLESH + ("egg", "dairy", "honey", "gelatin")}
    elif diet == "egg":
        banned = {f: "diet" for f in FLESH}
    elif diet == "non-veg" and meta.get("nonveg_types"):
        allowed = set().union(*(TYPES.get(str(t).lower(), set()) for t in meta["nonveg_types"]))
        banned = {f: "nonveg_type" for f in ("chicken", "beef", "pork", "goat", "sheep", "fish", "egg") if f not in allowed}
    for family, check in banned.items():
        strength = oracle.contains(code, family)
        if strength:
            out.append((check, f"{code} has {family}", strength))

    said = str(meta.get("allergy") or "")
    for picked in meta.get("allergy_codes") or []:
        if str(picked).upper() in oracle.codes.get(code, ()):
            out.append(("allergy_exact_code", f"{code} contains code {picked}", "strong"))
        # A made-up person's allergy is known; a real one is read off the code.
        families = oracle.families_of_pick(picked) if said == "real" else {"dairy" if said == "milk" else said}
        for family in sorted(families & set(FAMILIES)):
            strength = oracle.contains(code, family)
            if strength:
                out.append(("allergy_family", f"{code} has {family}", strength))
    if code in {_key(c) for c in meta.get("disliked") or []}:
        out.append(("dislike", code, "strong"))
    return out


def check(oracle: Oracle, scenario: dict, result: dict, handmade: dict) -> dict:
    meta = scenario["meta"]
    found: list = []
    info: list = []

    def fail(name, detail, strength="strong"):
        found.append({"check": name, "detail": detail, "strength": strength})

    # The whole filtered list and the swap path, not only this menu's candidates.
    for label, mask in (("list", result.get("kept")), ("swap", result.get("swap_kept"))):
        if not mask or mask.startswith("refused"):
            continue
        number, hits = int(mask, 16), defaultdict(list)
        for i, code in enumerate(oracle.all_codes):
            if number >> i & 1 and code in oracle.approved:
                for name, _, strength in forbidden(oracle, meta, code):
                    hits[(name, strength)].append(code)
        for (name, strength), codes in sorted(hits.items()):
            fail(f"{label}_{name}", f"{len(codes)} approved recipes, e.g. {codes[0]}", strength)

    pool = result.get("last_pool") or []
    planned = result.get("outcome") == "planned"
    for code in sorted({entry.split("|")[2] for entry in pool}):
        for name, detail, strength in forbidden(oracle, meta, code):
            fail(f"pool_{name}", detail, strength)
    if diet_of(meta.get("diet")) == "unknown" and (pool or planned):
        fail("unknown_diet_planned", f"diet word {meta.get('diet')!r} still got a plan")
    if result.get("outcome") == "crashed":
        fail("crashed", result.get("error", ""))
    if not planned:
        return {"violations": found, "info": info}

    raw = result.get("solver_menu") or []
    final = result.get("final_menu") or []
    for code in sorted({r["Recipe_Code"] for r in final}):
        for name, detail, strength in forbidden(oracle, meta, code):
            fail(f"menu_{name}", detail, strength)

    declared = {str(p["meal_time"]).strip().title() for p in scenario["tables"]["BE_Preference_onboarding"]
                if p.get("onboarding_id") in (scenario["onboarding_id"], None) and p.get("Reaction") != "disliked"}
    served = {(r["Day"], r["Meal_Time"]) for r in final if r["Dish_Type"] == "Main"}
    for day in range(1, 8):
        for meal in MAIN_MEALS:
            if meal in declared and (day, meal) not in served:
                had = any(e.startswith(f"{meal}|Main|") for e in pool)
                fail("meal_without_main", f"day {day} {meal} ({'had a candidate' if had else 'no candidate'})")

    for r in final:
        if r["Meal_Time"] in MAIN_MEALS and r["Dish_Type"] in COMPANIONS:
            title = oracle.subcategory.get(_key(r["Recipe_Code"]), "")
            if re.search(STAPLE, title.lower()):
                fail("staple_as_companion", f"{r['Recipe_Code']} ({title}) as {r['Dish_Type']}")

    caps = result.get("last_caps") or {}
    meal_gl, day_gl, day_kcal, protein = defaultdict(float), defaultdict(float), defaultdict(float), 0.0
    for r in raw:
        gl = (r["GL"] or 0.0) * r["Serving"]
        meal_gl[(r["Day"], r["Meal_Time"])] += gl
        day_gl[r["Day"]] += gl
        day_kcal[r["Day"]] += (r["kcal"] or 0.0) * r["Serving"]
        protein += (r["protein"] or 0.0) * r["Serving"]
    by_slot = caps.get("per_meal_gl_cap_by_slot") or {}
    for (day, meal), gl in meal_gl.items():
        cap = by_slot.get(meal, caps.get("effective_per_meal_gl_cap"))
        if cap is not None and gl > cap + 0.1:
            fail("gl_per_meal", f"day {day} {meal}: {gl:.1f} > {cap}")
    for day, gl in day_gl.items():
        cap = caps.get("effective_per_day_gl_cap")
        if cap is not None and gl > cap + 0.1:
            fail("gl_per_day", f"day {day}: {gl:.1f} > {cap}")
    if caps.get("eff_daily"):
        low, high = caps["eff_daily"] * caps["band_lo"], caps["eff_daily"] * caps["band_hi"]
        for day, kcal in day_kcal.items():
            if not low - 2 <= kcal <= high + 2:
                fail("energy_band", f"day {day}: {kcal:.0f} outside {low:.0f}-{high:.0f}")
        written = defaultdict(float)
        for r in final:
            written[r["Day"]] += r["kcal"] or 0.0
        short = [d for d, kcal in written.items() if kcal < low - 2]
        if short:
            info.append(f"after rounding, {len(short)} day(s) under the energy floor")

    eggs = lambda rows: {r["Day"] for r in rows if oracle.contains(r["Recipe_Code"], "egg")}
    flesh = lambda code: any(oracle.contains(code, f) == "strong" for f in FLESH)
    types = {str(t).strip().lower() for t in meta.get("nonveg_types") or []}
    pool_codes = [(e.split("|")[0], e.split("|")[2]) for e in pool]

    days = [d for d in meta.get("nonveg_days") or []]
    if diet_of(meta.get("diet")) == "non-veg" and days and any(flesh(c) for _, c in pool_codes):
        start = 0  # the plan starts on a Monday
        eligible = {d for d in range(1, 8) if WEEKDAYS[(start + d - 1) % 7] in days}
        meat_days = {r["Day"] for r in final if flesh(r["Recipe_Code"])}
        if meat_days - eligible:
            fail("meat_on_other_day", f"days {sorted(meat_days - eligible)}; allowed {sorted(eligible)}")
        need = len(eligible) // 2 + 1 if eligible else 0
        if len(meat_days & eligible) < need:
            fail("meat_days_short", f"{len(meat_days & eligible)} of {need} required", "possible")

    rules = handmade.get(meta.get("override") or "", {})
    if rules:
        def applies(rule, precondition, why):
            if not precondition:
                info.append(f"{rule} set but not in force: {why}")
            return precondition

        cap = rules.get("_user_per_meal_gl_cap_override")
        if cap and caps.get("effective_per_meal_gl_cap") != cap:
            fail("override_meal_gl_cap_lost", f"solver saw {caps.get('effective_per_meal_gl_cap')}, not {cap}")
        cap = rules.get("_user_per_day_gl_cap_override")
        if cap and caps.get("effective_per_day_gl_cap") != cap:
            fail("override_day_gl_cap_lost", f"solver saw {caps.get('effective_per_day_gl_cap')}, not {cap}")
        egg_pool = any(oracle.contains(c, "egg") for _, c in pool_codes)
        if rules.get("_egg_every_day_hard") and applies(
                "egg every day", "egg" in types and egg_pool, "non_veg_types has no Egg, or no egg candidate"):
            missing = set(range(1, 8)) - eggs(raw)
            if missing:
                fail("override_egg_every_day", f"none on days {sorted(missing)}")
        breakfast_pool = any(m == "Breakfast" and oracle.contains(c, "egg") for m, c in pool_codes)
        if rules.get("_egg_every_day_breakfast_hard") and applies(
                "egg at breakfast", "egg" in types and breakfast_pool,
                "non_veg_types has no Egg, or no egg candidate at breakfast"):
            missing = set(range(1, 8)) - eggs([r for r in raw if r["Meal_Time"] == "Breakfast"])
            if missing:
                fail("override_egg_at_breakfast", f"none on days {sorted(missing)}")
        # "Boiled egg (variant 1)" is a boiled egg too.
        boiled = lambda c: any(re.match(r"boiled egg\b", n.strip().lower()) for n in oracle.names.get(_key(c), ()))
        if rules.get("_boiled_egg_daily_hard") and applies(
                "boiled egg daily", any(boiled(c) for _, c in pool_codes), "no boiled egg candidate"):
            missing = set(range(1, 8)) - {r["Day"] for r in raw if boiled(r["Recipe_Code"])}
            if missing:
                fail("override_boiled_egg", f"none on days {sorted(missing)}")
        low, high = rules.get("_protein_g_per_kg_min"), rules.get("_protein_g_per_kg_max")
        weight = caps.get("weight")
        if low and high and weight:
            if not low * weight * 7 - 1 <= protein <= high * weight * 7 + 1:
                fail("override_protein", f"week {protein:.0f} g outside {low * weight * 7:.0f}-{high * weight * 7:.0f}")
    return {"violations": found, "info": info}
