# Backup of live Supabase tables, 2026-12-01 (taken before the final-dataset upload)

Full copies of the four tables exactly as they were on the server before "Final dataset - all recipes/upload_ready" was uploaded. Row counts were verified against the server at download time.

| Table | Rows | Files |
|---|---|---|
| Recipe | 4955 | Recipe.json / Recipe.csv |
| RecipeTagging | 4955 | RecipeTagging.json / RecipeTagging.csv |
| Recipes_ingredient | 33529 (Pkey 167643–201171) | Recipes_ingredient.json / Recipes_ingredient.csv |
| IFCT_USDA | 2458 | IFCT_USDA.json / IFCT_USDA.csv |

Use the **.json** files to restore. They keep the exact server types (numbers vs text, nulls); the .csv files are for viewing in Excel.

## What the upload changed
- **Recipe, RecipeTagging, IFCT_USDA:** updated in place by primary key (Recipe_Code / Food_code). IFCT_USDA gained 3 new codes: AK12, AK13, AK14.
- **Recipes_ingredient:** the 33524 new rows were inserted with Pkey 201172–234695, then the 33529 old rows (Pkey 167643–201171) were deleted.

## How to restore
- **Recipe / RecipeTagging / IFCT_USDA:** upsert the rows from the .json file on the primary key. For IFCT_USDA, also delete AK12, AK13, AK14.
- **Recipes_ingredient:**
  1. Delete rows with Pkey 201172–234695.
  2. Insert the rows from Recipes_ingredient.json (they keep their original Pkeys).

---

# Step 2: sync of name/category copy tables (same day, after the upload above)

Backed up before the change (verified against server counts):

| Table | Rows | Files |
|---|---|---|
| USER_Recipes_name_changed | 4923 | USER_Recipes_name_changed.json / .csv |
| Recipe_order | 4923 | Recipe_order.json / .csv |
| Rec_ADAM_yes_no | 676 | Rec_ADAM_yes_no.json / .csv |

## What changed (rows updated in place by Recipe_Code; no rows added or removed)
- **USER_Recipes_name_changed:** 577 rows. Updated 493 names (and the "ADAM (YES=1,NO=0)" name copy) and 117 categories (Recipe_Category, SubCategory, MainCategoryCode, MainCategory).
- **Recipe_order:** 540 rows. Updated 451 names and 118 categories (Recipe_Category, SubCategory).
- **Rec_ADAM_yes_no:** 191 rows. Updated 188 names and 3 categories.

Rules used:
- **Names:** changed only for recipes renamed in the new Recipe data, and only where the display name was still the old Recipe name (ignoring capitalisation).
- **Categories:** set to match the Recipe table everywhere.
- **Untouched:**
  - curated display names that differ from the Recipe name (e.g. "Tomato Bath");
  - 42 renamed recipes whose display name was customised. These are listed in display_names_for_review.csv for manual review.

## How to restore
Upsert the rows from each .json file on Recipe_Code.

---

# Step 3: low_cal_options refresh (same day)

Backup: low_cal_options.json / .csv (11 rows, taken before the change).

## What changed (all 11 rows, updated in place by Recipe_Code)
- All 22 nutrient columns were refreshed from the new `Recipe` data and **scaled to each item's Recommended_Servings**:
  factor = Recommended_Servings ÷ RecipeTagging.Portion (all 11 items use the same unit).
  The values now describe exactly the serving shown to the participant.
- "Energy Kcals" was recalculated as Energy_ENERC_KJ ÷ 4.184.
- B000087 description "Number\n" was cleaned to "Number".

Main fix: A000315 Kabuli Chana Sundal showed 1365.3 kcal; it now shows 183.6 kcal per ½ cup.

## How to restore
Upsert the rows from low_cal_options.json on Recipe_Code.
