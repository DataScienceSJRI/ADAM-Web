"""The three recipes suggested for each dish of a photo meal."""

from services.meal_matching import _words, suggest


def _recipes(*names):
    return [
        {"recipe_code": f"R{i}", "recipe_name": n, "words": set(_words(n)), "text": " ".join(_words(n))}
        for i, n in enumerate(names)
    ]


def _names(found):
    return [c["recipe_name"] for c in found]


def test_plain_name_beats_longer_ones_and_stops_at_three():
    recipes = _recipes("Masala dosa", "Karnataka style masala dosa", "Plain dosa", "Set dosa", "Rava dosa")
    found = suggest(["masala dosa"], recipes)
    assert _names(found)[0] == "Masala dosa" and len(found) == 3


def test_no_egg_recipe_for_a_dish_without_egg():
    recipes = _recipes("Egg roast masala dosa", "Karnataka style masala dosa")
    assert _names(suggest(["masala dosa"], recipes))[0] == "Karnataka style masala dosa"


def test_spellings_and_variants():
    recipes = _recipes("Phulka (variant 1)", "Phulka (variant 2)", "Chapathi")
    assert _names(suggest(["chapati"], recipes)) == ["Chapathi"]
    assert len(suggest(["phulka"], recipes)) == 1


def test_alternates_help_when_the_name_finds_nothing():
    recipes = _recipes("Plain dosa", "Idli")
    assert _names(suggest(["crispy crepe", "plain dosa"], recipes)) == ["Plain dosa"]


def test_nothing_close_gives_nothing():
    assert suggest(["pizza"], _recipes("Idli", "Sambar")) == []
