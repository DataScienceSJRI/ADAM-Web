"""Who may be served what: allergies, diet words, and filters that cannot run.

All data here is made up. The ingredient spellings and food codes follow the
shape of the real tables.
"""
import pytest

from models.schemas import GeneratePlanRequest
from routers.plan import _run_plan_background
from services import data_loader, replacement
from services.food_rules import FAMILIES, FilterError, families_of
from services.plan_retry_sweep import _is_failed_status
from services.profile_builder import build_profile
from tests.fake_db import FakeDB

# code, dish name, [(food code, ingredient text, food group)], vegetarian, ovo
PANTRY = [
    ("PEANUT_CHUTNEY", "Chutney", [("H012", "roasted peanuts (moongphali)", "Nuts and Oil Seeds")], 1, 0),
    ("GROUNDNUT_UPMA", "Upma", [("T099", "groundnut oil", "Edible Oils and Fats")], 1, 0),
    ("PB_TOAST", "Toast", [("16098", "peanut butter, smooth style, with salt", "MISSING"),
                           ("18064", "bread, wheat", "MISSING")], 1, 0),
    ("COCONUT_STEW", "Stew", [("H007", "coconut milk", "Nuts and Oil Seeds")], 1, 0),
    ("CURD_RICE", "Curd rice", [("SJ5", "curd (dahi / yogurt)", "Milk and Milk Products")], 1, 0),
    ("PANEER_CURRY", "Curry", [("L003", "paneer", "Milk and Milk Products")], 1, 0),
    ("GHEE_ROAST", "Roast", [("T013", "ghee", "Edible Oils and Fats")], 1, 0),
    ("TIKKA", "Paneer tikka", [("D010", "capsicum", "Other vegetables")], 1, 0),
    ("EGG_CURRY", "Curry", [("M001", "whole eggs", "Egg and Egg Products")], 0, 1),
    ("BRINJAL_FRY", "Fry", [("D012", "brinjal (baingan / eggplant)", "Other vegetables")], 1, 0),
    ("CHAPATHI", "Chapathi", [("A019", "whole wheat flour", "Cereals and Millets")], 1, 0),
    ("RAVA_IDLI", "Rava idli", [("A021", "sooji (semolina/ rava)", "Cereals and Millets")], 1, 0),
    ("RAGI_ROTI", "Ragi roti", [("A010", "ragi flour", "Cereals and Millets")], 1, 0),
    ("RICE", "Rice", [("A015", "rice", "Cereals and Millets")], 1, 0),
    ("PRAWN_FRY", "Fry", [("S008", "prawns", "Marine Shellfish")], 0, 0),
    ("FISH_CURRY", "Meen kuzhambu", [("P010", "Allathi (Elops machnata)", "Marine Fish")], 0, 0),
    ("KARELA_FRY", "Fry", [("D005", "karela (bitter gourd/ pavakkai)", "Other vegetables")], 1, 0),
    ("HONEY_FRUIT", "Fruit", [("I003", "honey", "Sugars")], 1, 0),
    ("CHICKEN", "Chicken", [("N001", "chicken", "Poultry")], 0, 0),
    ("TOMATO_SOUP", "Soup", [("D076", "tomato", "Other vegetables")], 1, 0),
]
ALL = {row[0] for row in PANTRY}
FOODS = {  # what the pickers offer: code -> (name, group)
    "H012": ("Ground nut (Arachis hypogaea)", "Nuts and Oil Seeds"),
    "A019": ("Wheat flour, atta (Triticum aestivum)", "Cereals and Millets"),
    "L002": ("Milk, whole, Cow", "Milk and Milk Products"),
    "M001": ("Egg, poultry, whole, raw", "Egg and Egg Products"),
    "Q007": ("Tiger prawns, brown (Solenocera crassicornis)", "Marine Shellfish"),
    "P001": ("Allathi (Elops machnata)", "Marine Fish"),
    "D004": ("Bitter gourd, jagged, teeth ridges, elongate (Momordica charantia)", "Other vegetables"),
    "6070": ("Soup, chunky beef, canned, ready-to-serve", "MISSING"),
}


def pantry(*, allergy=(), health=None, diet=None, meats=None, restrictions=None, broken=()):
    ingredients = [
        {"Recipe_Code": code, "Recipe_Name": name, "Food_Code": food, "Ing_Id": str(100 + n), "Ingredients": text,
         "IFCT_NAME": text, "Food_Group": group}
        for n, (code, name, lines, _, _) in enumerate(PANTRY) for food, text, group in lines]
    details = {"user_id": "u", "onboarding_id": "o", "dietary_type": diet, "diet_restrictions": restrictions,
               "non_veg_types": meats,
               "health_details": health if health is not None else {"allergy_food_codes": list(allergy)}}
    return FakeDB({
        "Recipe": [{"Recipe_Code": c, "Recipe_Name": n} for c, n, *_ in PANTRY],
        "RecipeTagging": [{"Recipe_Code": c, "Recipe Name": n, "Vegetarian": v, "Ovo-vegetarian": o}
                          for c, n, _, v, o in PANTRY],
        "Recipes_ingredient": ingredients,
        "IFCT_USDA": [{"Food_code": c, "Food_name": n, "Food_Group": g} for c, (n, g) in FOODS.items()],
        "Nonveg_Options": [{"Food Item": "Chicken", "Codes": "N001"}, {"Food Item": "Fish", "Codes": "P010"}],
        "BE_Preference_onboarding_details": [details],
        "BE_Basic_Details": [{"user_id": "u", "Age": 40, "Gender": "Male", "Weight": 70, "Height": 170,
                              "Activity_levels": "Sedentary"}],
        "BE_Onboarding_Sessions": [{"user_id": "u", "onboarding_id": "o", "plan_status": "generating"}],
    }, broken=broken)


def served(db, use_db):
    use_db(db)
    profile = build_profile("u")
    return set(data_loader.load_data_from_supabase("u", profile, onboarding_id="o")["recipes"]["Recipe_Code"])


# -- allergies ---------------------------------------------------------------

@pytest.mark.parametrize("code,left_out", [
    ("H012", {"PEANUT_CHUTNEY", "GROUNDNUT_UPMA", "PB_TOAST"}),
    ("A019", {"CHAPATHI", "RAVA_IDLI", "PB_TOAST"}),                       # not ragi or rice
    ("L002", {"CURD_RICE", "PANEER_CURRY", "GHEE_ROAST", "TIKKA"}),        # not coconut milk or peanut butter
    ("M001", {"EGG_CURRY"}),                                               # not eggplant
    ("Q007", {"PRAWN_FRY"}),                                               # a code no recipe uses
    ("P001", {"FISH_CURRY"}),                                              # a fish with no "fish" in its name
    ("D004", {"KARELA_FRY"}),                                              # another variety of the same food
    ("a019", {"CHAPATHI", "RAVA_IDLI", "PB_TOAST"}),
], ids=["peanut", "wheat", "milk", "egg", "prawn", "fish", "bitter-gourd", "lower-case"])
def test_an_allergy_covers_every_form_of_the_food(use_db, code, left_out):
    db = pantry(allergy=[code])
    assert ALL - served(db, use_db) == left_out
    assert replacement._fetch_allergen_codes(db, "u") == left_out          # swaps agree with plans


def test_an_old_ingredient_id_still_counts(use_db):
    assert ALL - served(pantry(allergy=["100"]), use_db) == {"PEANUT_CHUTNEY"}


def test_several_allergies_add_up(use_db):
    left = ALL - served(pantry(allergy=["M001", "Q007"]), use_db)
    assert left == {"EGG_CURRY", "PRAWN_FRY"}


def test_health_details_saved_as_text_are_still_read(use_db):
    db = pantry(health='{"allergy_food_codes": ["M001"]}')
    assert ALL - served(db, use_db) == {"EGG_CURRY"}


@pytest.mark.parametrize("name,families", [
    ("Egg, poultry, whole, raw", {"egg"}),                    # not chicken
    ("Cookies, peanut butter, commercially prepared", {"peanut"}),   # not dairy
    ("Milk, goat", {"milk"}),                                 # not goat meat
    ("Coconut, kernel, fresh (Cocos nucifera)", {"coconut"}),
    ("Nuts, cashew nuts, dry roasted", {"cashew"}),
    ("Soup, chunky beef, canned", {"beef"}),
    ("Goat, shoulder", {"mutton"}),
    ("Brinjal (Solanum melongena)", set()),
    ("Eggplant, raw", set()),
])
def test_a_chosen_food_is_put_in_the_right_family(name, families):
    assert families_of({name}) == families


def test_a_food_code_nobody_knows_stops_the_plan(use_db):
    with pytest.raises(FilterError, match="ZZZ9"):
        served(pantry(allergy=["ZZZ9"]), use_db)


# -- filters that cannot run ---------------------------------------------------

@pytest.mark.parametrize("table,setup", [
    ("Recipes_LU", {}),
    ("Recommendation", {}),
    ("BE_Preference_onboarding_details", {}),
    ("Recipes_ingredient", {"allergy": ["M001"]}),
    ("IFCT_USDA", {"allergy": ["M001"]}),
    ("RecipeTagging", {"diet": "Veg"}),
    ("Recipes_ingredient", {"diet": "Vegan"}),
    ("Nonveg_Options", {"diet": "Non Veg", "meats": ["Fish"]}),
    ("Recipes_ingredient", {"diet": "Non Veg", "meats": ["Fish"]}),
])
def test_a_filter_that_cannot_be_applied_stops_the_plan(use_db, table, setup):
    use_db(pantry(broken={table}, **setup))
    profile = {"diet_type": {"Veg": "veg", "Vegan": "vegan", "Non Veg": "non-veg"}.get(setup.get("diet")),
               "non_veg_types": setup.get("meats")}
    with pytest.raises(Exception) as stopped:
        data_loader.load_data_from_supabase("u", profile, onboarding_id="o")
    assert isinstance(stopped.value, FilterError), stopped.value


def test_a_diet_that_leaves_nothing_stops_the_plan(use_db):
    db = pantry(diet="Veg")
    for tag in db.tables["RecipeTagging"]:
        tag["Vegetarian"] = 0
    with pytest.raises(FilterError, match="No recipe fits"):
        served(db, use_db)


def test_a_stopped_plan_is_reported_and_nothing_is_saved(use_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = use_db(pantry(broken={"Recipes_LU"}))
    _run_plan_background("u", GeneratePlanRequest(onboarding_id="o", week_no=1), build_profile("u"))
    status = db.tables["BE_Onboarding_Sessions"][0]["plan_status"]
    assert status.startswith("error") and "Recipes_LU" in status, status
    assert _is_failed_status(status)            # so the retry sweep picks it up
    assert not db.tables.get("Recommendation")


# -- diet ------------------------------------------------------------------------

@pytest.mark.parametrize("word,expected", [
    ("Veg", "veg"), ("Vegetarian", "veg"), ("Non Veg", "non-veg"), ("Vegan", "vegan"), ("Eggtarian", "egg"),
    ("Eggatarian", "egg"), ("Ovo Veg", "ovo-veg"), ("ovo  veg", "ovo-veg"), (" VEG ", "veg"),
    ("", None), (None, None),
])
def test_diet_words(use_db, word, expected):
    use_db(pantry(diet=word))
    assert build_profile("u")["diet_type"] == expected


@pytest.mark.parametrize("word,older,expected", [
    (None, "Vegan", "vegan"),            # an old row with the diet in the old column
    (None, "Diabetic, Gluten Free", None),
    ("Veg", "Non Veg", "veg"),           # the new column wins
])
def test_the_old_diet_column_is_a_fallback(use_db, word, older, expected):
    use_db(pantry(diet=word, restrictions=older))
    assert build_profile("u")["diet_type"] == expected


def test_an_unknown_diet_word_is_refused_everywhere(use_db):
    db = pantry(diet="Jain")
    with pytest.raises(FilterError, match="jain"):
        served(db, use_db)
    assert replacement._fetch_diet_allowed_codes(db, "jain") == set()


DAIRY_EGG_HONEY = {"CURD_RICE", "PANEER_CURRY", "GHEE_ROAST", "TIKKA", "EGG_CURRY", "HONEY_FRUIT"}
MEAT_FISH = {"PRAWN_FRY", "FISH_CURRY", "CHICKEN"}


@pytest.mark.parametrize("word,left_out", [
    ("Veg", MEAT_FISH | {"EGG_CURRY"}),
    ("Eggtarian", MEAT_FISH),
    ("Vegan", MEAT_FISH | DAIRY_EGG_HONEY),
])
def test_each_diet_serves_only_what_it_allows(use_db, word, left_out):
    db = pantry(diet=word)
    assert ALL - served(db, use_db) == left_out
    allowed = replacement._fetch_diet_allowed_codes(db, build_profile("u")["diet_type"])
    assert ALL - allowed == left_out                                      # swaps agree with plans


# -- look-alikes -----------------------------------------------------------------

@pytest.mark.parametrize("family,text,expected", [
    ("peanut", "mixed nuts, without peanuts, unsalted", False),
    ("peanut", "mixed nuts, with peanuts, salted", True),
    ("wheat", "bread, gluten-free, white, made with rice flour", False),
    ("wheat", "bread, white, commercially prepared", True),
    ("wheat", "rice rava", False),
    ("wheat", "chiroti rava", True),
    ("wheat", "buckwheat flour", False),
    ("milk", "coconut milk", False),
    ("milk", "soybean, curd cheese", False),
    ("milk", "salad with curd", True),
    ("egg", "egg plant, raw", False),
    ("egg", "salad dressing, mayonnaise, regular", True),
    ("shellfish", "oyster mushrooms", False),
])
def test_look_alike_ingredients(family, text, expected):
    assert FAMILIES[family].found_in(text) is expected
