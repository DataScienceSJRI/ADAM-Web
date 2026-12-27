"""What a participant must never be offered: diet words and allergies.

Shared by plan generation (services/data_loader.py) and swaps
(services/replacement.py), so the two cannot drift apart.

Where a rule has to guess, it leaves the dish out: a dish wrongly left out
costs some variety, a dish wrongly offered can cost a reaction.
"""
from __future__ import annotations

import json
import re

import pandas as pd


class FilterError(RuntimeError):
    """A diet, allergy or dislike filter could not be applied.

    Raised instead of carrying on unfiltered: no plan is better than a plan
    nobody checked.
    """


# -- diet words ---------------------------------------------------------------

# Everything the app, the web and older rows are known to save, and the word the
# planner uses for it.
DIET_WORDS = {
    "veg": "veg", "vegetarian": "veg",
    "non veg": "non-veg", "non-veg": "non-veg", "nonveg": "non-veg", "non vegetarian": "non-veg",
    "vegan": "vegan",
    "egg": "egg", "eggtarian": "egg", "eggatarian": "egg", "eggetarian": "egg",
    "ovo veg": "ovo-veg", "ovo-veg": "ovo-veg", "ovo vegetarian": "ovo-veg",
}
KNOWN_DIETS = frozenset(DIET_WORDS.values())


def diet_type_for(word) -> str | None:
    """None for no answer. A word nobody knows comes back as it is, so the
    filters can refuse it rather than treat it as "eats anything"."""
    cleaned = " ".join(str(word or "").split()).lower()
    if not cleaned:
        return None
    return DIET_WORDS.get(cleaned, cleaned)


def check_diet_type(diet_type: str | None) -> None:
    if diet_type and diet_type not in KNOWN_DIETS:
        raise FilterError(f"Unknown diet type '{diet_type}'. Correct it in the profile before planning.")


# -- food families -------------------------------------------------------------


class _Family:
    def __init__(self, contains: str, is_it: str, not_this: tuple[str, ...] = (), groups: tuple[str, ...] = (),
                 leads: bool = False):
        self.contains = re.compile(rf"\b(?:{contains})\b")  # an ingredient or dish has it
        self.is_it = re.compile(rf"\b(?:{is_it})")          # the chosen food is one of it
        self.leads = leads                                   # ...only if a part of its name starts so
        self.not_this = [re.compile(p) for p in not_this]   # look-alikes, removed before matching
        self.groups = frozenset(groups)                     # food groups that are wholly this

    def is_named_by(self, segments: list[str]) -> bool:
        parts = segments[:2]
        if self.leads:
            return any(self.is_it.match(part) for part in parts)
        return bool(self.is_it.search(" ".join(parts)))

    def found_in(self, text: str) -> bool:
        for pattern in self.not_this:
            text = pattern.sub(" ", text)
        return bool(self.contains.search(text))


_OTHER_GRAIN = (r"(?:rice|ragi|jowar|jola(?:da)?|bajra|sajje|akki|makk?i(?: ka| ki)?|corn|gram|besan|chick ?pea|"
                r"amaranth|barley|millet|sorghum|tapioca|potato|soy|soya|rajgira|singhara|kuttu|oats?|idli|glass)")

FAMILIES: dict[str, _Family] = {
    "peanut": _Family(r"peanuts?|ground[ -]?nuts?|moongphali|mungfali|mixed nuts",
                      r"peanut|ground[ -]?nut", (r"mixed nuts, without peanuts", r"without peanuts")),
    "cashew": _Family(r"cashew(?:s|nuts?)?|kaju|mixed nuts", r"cashew|kaju"),
    "almond": _Family(r"almonds?|badam|mixed nuts", r"almond|badam"),
    "walnut": _Family(r"walnuts?|akhrot|mixed nuts", r"walnut|akhrot"),
    "pistachio": _Family(r"pistachios?|pista|mixed nuts", r"pista"),
    "milk": _Family(
        r"milks?|curds?|dahi|yogh?urts?|yougurts?|paneer|cheese\w*|butter|buttermilk|buttery|butterscotch|"
        r"butterfinger|ghee|creams?|creamy|khoa|khoya|khova|mawa|whey|casein|lassi|raita|shrikhand|kulfi|"
        r"malai|makhan|milkshake|custard",
        r"(?:milk|curd|dahi|yogh?urt|paneer|cheese|butter\b|buttermilk|ghee|ice ?cream|cream|khoa|khoya|whey)",
        (r"(?:coconut|almond|soy|soya|oat|rice|cashew) ?(?:milk|cream|yogh?urt|curd)s?",
         r"non[ -]?dairy[^,|]*", r"vegan [a-z ]*",
         r"(?:peanut|almond|cashew|sesame|apple|fruit|cocoa|shea|seed) butters?",
         r"butter ?(?:head|nut)", r"butter beans?", r"bread and butter pickles?",
         r"(?:tofu|bean) (?:yogh?urt|curd)", r"soy ?bean,? curd(?: cheese)?",
         r"custard apples?", r"cream of (?:tartar|wheat|rice)", r"cream[- ]style corn",
         r"basis for ice cream coatings"),
        ("Milk and Milk Products",), leads=True,
    ),
    "egg": _Family(r"eggs?|mayonnaise|mayo|meringue|eggnog|anda", r"egg(?!plant)|omel",
                   (r"egg ?plants?", r"egg[ -]?less", r"egg[ -]free"), ("Egg", "Egg and Egg Products")),
    "wheat": _Family(
        r"wheat|triticum|atta|maida|semolina|sooji|suji|rava|rawa|dalia|couscous|seitan|bulgur|durum|farina|"
        r"spelt|bread|breads|breadcrumbs?|buns?|rolls?|pasta|spaghetti|macaroni|noodles?|vermicelli|semiya|"
        r"sevai|pizza|burgers?|bagels?|croissants?|muffins?|pancakes?|waffles?|crackers?|cookies?|biscuits?|"
        r"cakes?|pastry|pastries|chapath?i|rot+i|paratha|parotta|phulka|puri|poori|naan|bhatura|kulcha|"
        r"samosa|shoyu|soy sauce|soya sauce",
        r"(?:whole )?wheat|flour wheat|atta\b|maida|semolina|sooji|suji|rava\b|bread wheat",
        (r"buck ?wheat",
         _OTHER_GRAIN + r" (?:atta|rava|rawa|flour|vermicelli|noodles?|semiya|sevai|rot+i|dosa|bread|puri|"
                        r"poori|paratha|cakes?|crackers?)",
         r"(?:atta|rava|rawa|flour) \((?:rice|ragi|jowar|bajra|corn)[^)]*\)",
         r"(?:\w+, )?gluten[- ]free.*"),
    ),
    "fish": _Family(
        r"fish|fishes|anchov\w+|sardines?|mackerel|tuna|salmon|pomfret|seerfish|surmai|rohu|catla|hilsa|"
        r"tilapia|cod|trout|herring|kingfish|bombil|bangda|haddock|halibut|snapper",
        r"fish",
        groups=("Marine Fish", "Fresh Water Fish and Shellfish"),
    ),
    "shellfish": _Family(
        r"prawns?|shrimps?|crabs?|lobsters?|cray ?fish|shell ?fish|crustaceans?|mussels?|clams?|oysters?|"
        r"squids?|octopus|scallops?|mollus[ck]s?|jhinga",
        r"prawn|shrimp|crab|lobster|cray ?fish|shell ?fish|crustacean|mussel|clam|oyster|squid|mollus|"
        r"[a-z]+ prawn",
        (r"oyster mushrooms?", r"crab ?apples?"),
        ("Marine Shellfish", "Marine Mollusks"),
    ),
    "soy": _Family(r"soy|soya|soy ?beans?|soya ?beans?|soy ?milk|soya ?milk|soy ?burgers?|tofu|edamame|miso|"
                   r"tempeh|shoyu|tamari", r"soy|tofu|[a-z]+ soy"),
    "sesame": _Family(r"sesame|gingelly|tahini|til|ellu", r"sesame|gingelly|tahini|[a-z]+ sesame"),
    "mustard": _Family(r"mustard|rai|sarson", r"mustard|spices mustard"),
    "coconut": _Family(r"coconuts?|kopra|copra|nariyal", r"coconut|nuts coconut"),
    "beef": _Family(r"beef|veal|hamburgers?", r"beef|veal|[a-z]+ beef|meat beef", (r"hamburger (?:buns?|rolls?)",)),
    "pork": _Family(r"pork|ham|bacon|pepperoni|salami|lard|sausages?", r"pork|bacon|ham\b|[a-z]+ pork",
                    (r"(?:chicken|turkey|veg(?:etable|etarian)?|soy) (?:sausages?|bacon|ham)", r"meatless[^,|]*")),
    "chicken": _Family(r"chicken", r"chicken|[a-z]+ chicken", (r"chicken of the sea",)),
    "mutton": _Family(r"mutton|goat|lamb|sheep", r"mutton|goat|lamb|sheep|meat (?:goat|lamb)",
                      (r"(?:goat|sheep)(?:'s)? (?:milk|cheese)", r"lamb'?s? (?:lettuce|quarters)")),
}
# A food that is both ("milk, goat") is the dairy kind, not the meat.
_NOT_THE_MEAT = re.compile(r"\b(?:milk|cheese|curd)\b")

# A vegan is also a vegetarian; these are what the vegetarian flag lets through.
VEGAN_EXCLUDES = ("milk", "egg")
_HONEY_GELATIN = _Family(r"honey|gelatins?", r"(?!x)x", (r"honey ?dew(?: melon)?",))

# Words that name a shelf rather than a food ("Spices, cinnamon" is cinnamon).
_SHELF_WORDS = frozenset({
    "babyfood", "baby food", "beverages", "bread", "cake", "candies", "cereals", "cookies", "crackers",
    "crustaceans", "fast foods", "fish", "flour", "formulated bar", "meat", "miscellaneous foods", "mollusks",
    "new food", "nuts", "oil", "pie", "restaurant", "salad dressing", "sauce", "seeds", "snacks", "soup", "spices",
})

_TEXT_COLUMNS = ("Ingredients", "IFCT_NAME", "IFCT_ING_NAME", "Ingredients_name_Matched(Matching)")


def _segments(name: str) -> list[str]:
    """'Ground nut (Arachis hypogaea), raw' -> ['ground nut', 'raw']."""
    plain = re.sub(r"\([^)]*\)", " ", str(name or "").lower())
    return [" ".join(part.split()) for part in plain.split(",") if part.strip()]


def _own_name_pattern(name: str) -> re.Pattern | None:
    """Matches the food itself in any variety, for foods no family covers
    ('Bitter gourd, jagged' -> every bitter gourd)."""
    head = next((s for s in _segments(name) if s not in _SHELF_WORDS), None)
    if not head or len(head) < 3:
        return None
    forms = {head, head + "s", head + "es", head.removesuffix("s")}
    if head.endswith("es"):
        forms.add(head.removesuffix("es"))
    return re.compile(r"\b(?:%s)\b" % "|".join(sorted(map(re.escape, forms), key=len, reverse=True)))


def families_of(names: set[str], food_group: str = "") -> set[str]:
    """The families a chosen food belongs to."""
    found: set[str] = set()
    for name in names:
        segments = _segments(name)
        if not segments:
            continue
        primary = " ".join(segments[:2])
        for key, family in FAMILIES.items():
            if family.is_named_by(segments) and not (key == "mutton" and _NOT_THE_MEAT.search(primary)):
                found.add(key)
    found.update(key for key, family in FAMILIES.items() if food_group and food_group in family.groups)
    return found


def _upper(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.upper()


def _recipe_texts(ingredients: pd.DataFrame) -> pd.DataFrame:
    """One row per ingredient line and one per dish name: recipe code and text."""
    frames = []
    codes = _upper(ingredients["Recipe_Code"])
    for column in (*_TEXT_COLUMNS, "Recipe_Name"):
        if column in ingredients.columns:
            frames.append(pd.DataFrame({"code": codes, "text": ingredients[column].fillna("").astype(str).str.lower()}))
    if not frames:
        return pd.DataFrame(columns=["code", "text"])
    return pd.concat(frames, ignore_index=True).drop_duplicates()


def _require_ingredients(ingredients: pd.DataFrame | None) -> None:
    if ingredients is None or ingredients.empty or "Recipe_Code" not in ingredients.columns:
        raise FilterError("The ingredient list could not be read, so allergies and diet cannot be checked.")


def _codes_with(ingredients: pd.DataFrame, families: list[_Family], patterns: list[re.Pattern]) -> set[str]:
    found: set[str] = set()
    texts = _recipe_texts(ingredients)
    if not texts.empty and (families or patterns):
        unique = texts["text"].unique()
        hits = {t for t in unique if any(f.found_in(t) for f in families) or any(p.search(t) for p in patterns)}
        found.update(texts.loc[texts["text"].isin(hits), "code"])
    groups = set().union(*(f.groups for f in families)) if families else set()
    if groups and "Food_Group" in ingredients.columns:
        found.update(_upper(ingredients.loc[ingredients["Food_Group"].isin(groups), "Recipe_Code"]))
    return found


def recipes_not_vegan(ingredients: pd.DataFrame) -> set[str]:
    """Recipes with dairy, egg, honey or gelatin in them."""
    _require_ingredients(ingredients)
    return _codes_with(ingredients, [FAMILIES[k] for k in VEGAN_EXCLUDES] + [_HONEY_GELATIN], [])


def recipes_with_allergens(sb, allergy_codes: set[str], ingredients: pd.DataFrame) -> set[str]:
    """Recipe codes to leave out for these allergy food codes.

    The pickers save a food code (IFCT_USDA.Food_code); older rows may hold an
    ingredient id. Both are matched, and a food code is then widened to every
    variety of that food: the peanut codes are one allergy, not thirty.
    """
    codes = {str(c).strip().upper() for c in allergy_codes if str(c).strip()}
    if not codes:
        return set()
    _require_ingredients(ingredients)

    exact = pd.Series(False, index=ingredients.index)
    for column in ("Food_Code", "Ing_Id"):
        if column in ingredients.columns:
            exact |= _upper(ingredients[column]).isin(codes)
    excluded = set(_upper(ingredients.loc[exact, "Recipe_Code"]))

    listed = (
        sb.table("IFCT_USDA").select("Food_code, Food_name, Food_Group")
        .in_("Food_code", sorted(codes)).execute().data
    ) or []
    names: dict[str, set[str]] = {}
    groups: dict[str, str] = {}
    for row in listed:
        code = str(row.get("Food_code") or "").strip().upper()
        names.setdefault(code, set()).add(str(row.get("Food_name") or ""))
        groups[code] = str(row.get("Food_Group") or "")
    # A food code no list names any more can still be named by the recipes using it.
    if "Food_Code" in ingredients.columns:
        keys = _upper(ingredients["Food_Code"])
        unnamed = keys.isin(codes - set(names))
        for column in ("IFCT_NAME", "Ingredients"):
            if column in ingredients.columns:
                for code, name in zip(keys[unnamed], ingredients.loc[unnamed, column]):
                    if isinstance(name, str):
                        names.setdefault(code, {name})

    # An old ingredient id is matched as it is and not widened: the same id sits
    # on unrelated ingredients in places, so it does not say which food was meant.
    ids = set(_upper(ingredients["Ing_Id"])) if "Ing_Id" in ingredients.columns else set()

    families: set[str] = set()
    patterns: list[re.Pattern] = []
    for code in sorted(codes):
        if code not in names:
            if code in ids:
                continue
            raise FilterError(f"Allergy food code '{code}' is not a known food, so it cannot be checked.")
        own = families_of(names[code], groups.get(code, ""))
        families |= own
        if not own:
            patterns += [p for p in map(_own_name_pattern, names[code]) if p is not None]

    return excluded | _codes_with(ingredients, [FAMILIES[k] for k in sorted(families)], patterns)


def allergy_codes_in(rows) -> set[str]:
    """The allergy food codes saved in these onboarding rows' health_details."""
    codes: set[str] = set()
    for details in rows:
        if isinstance(details, str):
            try:
                details = json.loads(details)
            except ValueError as exc:
                raise FilterError("The saved health details cannot be read, so allergies cannot be checked.") from exc
        if isinstance(details, dict):
            codes.update(str(c).strip() for c in (details.get("allergy_food_codes") or []) if c is not None)
    return {c for c in codes if c}
