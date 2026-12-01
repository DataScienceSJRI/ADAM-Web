# Schema check: "Final dataset - all recipes" vs live Supabase (checked 2026-12-01)

Verdict: **not uploadable as-is.** Each file needs small format fixes. The data inside is internally consistent:
- no duplicate or empty keys;
- every numeric column parses;
- category codes agree across files and all exist in the SubCategory master;
- every recipe has ingredients.

## Required fixes before upload

### All 4 files
- First column is an unnamed pandas index (`,` header). **Drop it.** No server table has this column.

### a_Recipes_All_ADAM.csv → `Recipe` (4955 rows, same codes as server)
- Extra column **`Vit_D2_D3`**: not on server. Drop it, or add the column to the table first.
- Everything else matches (28 columns, types OK, `Servings` is integer).

### a_RecipeTagging_Format_verification_All_ADAM.csv → `RecipeTagging` (4955 rows, same codes)
- Header **`Recipe code`** must be **`Recipe_Code`** (primary key; upload fails without it).
- Header **`North `** (trailing space) must be **`North`**.
- Extra columns **`SubCategory_Name`, `MainCategory_Name`**: not on server. Drop them, or add the columns.
- **Flag columns are written as `1.0` / `0.0`; the server and the code expect `1` / `0`.**
  - Affected columns: North, South, Continental, Breakfast, Lunch, Dinner, Snack, Dessert, Vegetarian, Non vegetarian, Ovo-vegetarian, Beverages, Savoury, Sweet, Spicy.
  - The code compares to the text `"1"` (Functions_Base meal-time eligibility, adaptive_preferences egg/veg detection), so `1.0` would silently break meal-time and diet-type filtering. **Convert to integers.**
- `Portion weight (g)` is `225.0` where the server has `225`. Harmless (parsed as a number), but `225` is cleaner.

### a_RecipeINGDB_Format_verification_All_ADAM.csv → `Recipes_ingredient` (33524 rows; server has 33529)
- Missing **`Pkey`**: primary key, required, no default. Add a unique integer per row, or the upload fails.
- Missing `UID` (optional). Can be left empty.
- **`Servings` is `1.0`; the server type is bigint**, so a CSV import will reject `1.0`. Convert to `1`.
- `No_of_servings` (`1.0`) and `Ing_Id` (`121.0`) are text on the server. They upload, but differ from the current `1` / `121` style.

### a_BaseIFCT_All_ADAM.csv → `IFCT_USDA` (2461 rows; server has 2458)
- **Different column naming from the server.** The file uses `Energy_ENERC_KJ`, `Protein_PROTCNT_g`, …; the server uses `Energy.ENERC_KJ`, `Protein.PROTCNT_g`, … (dots), plus `No._of_Regions` and `TotalFolatesB9.FOLSUM_?g`.
- The file also has `Carbohydrate_g`, `Sodium_mg`, `VITE_mg`, `PhosphorusP_mg`, `PotassiumK_mg`, `Cholesterol_mg`, `Vit_D2_D3`, which don't exist on the server.
- Only `Food_code`, `Food_name` (and `Food_Group`) are used, by the frontend allergy search. Either recreate the table with the file's columns, or upload only matching columns.

## Content changes vs server (not errors, for awareness)
- 504 recipe names changed (e.g. A000005 "Ginger chutney" → "Ginger chutney with chana dal").
- Nutrients recalculated for ~2,100–2,300 recipes. Some changes are large, e.g. A000002 Tomato bath energy 1223 → 885 kJ, carbs 43.6 → 22.1 g.
- About 2,900 portion descriptions/weights and about 100–180 meal/diet flags changed.
- 25 category changes. Worth a second look: **A004419 "Butter milk" H1A → F2D**, which takes it out of the buttermilk/curd group.
- All the direct fixes made in Supabase on 2026-11-24 / 12-01 are already present in these files (puri C1C, bottle gourd and Rice with Dal spellings, bhel G2D, omelette I1F, peanuts 3 Tbsp / 30 g).

## Other tables to keep in sync
Names and categories also live in `USER_Recipes_name_changed` (display names shown in plans), `Recipe_order` and `Rec_ADAM_yes_no`. They aren't in this folder.
- If only Recipe/RecipeTagging are uploaded, plans will keep showing the **old names** for the 504 renamed recipes.
- The 25 recategorised recipes will be inconsistent between tables.
