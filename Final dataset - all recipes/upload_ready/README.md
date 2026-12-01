# Upload-ready files (built 2026-12-01 from "Final dataset - all recipes")

Each file matches its live Supabase table exactly: column names, column order, and value formats. Verified against the server schema: every required column filled, numeric columns parse, integer columns have no decimals, no duplicate primary keys.

| File | Server table | Rows | Source file |
|---|---|---|---|
| Recipe.csv | Recipe | 4955 | a_Recipes_All_ADAM.csv |
| RecipeTagging.csv | RecipeTagging | 4955 | a_RecipeTagging_Format_verification_All_ADAM.csv |
| Recipes_ingredient.csv | Recipes_ingredient | 33524 | a_RecipeINGDB_Format_verification_All_ADAM.csv |
| IFCT_USDA.csv | IFCT_USDA | 2461 | a_BaseIFCT_All_ADAM.csv |

## What was changed from the source files (format only, no data values changed)
- **All files:** removed the unnamed index column.
- **Recipe:** removed `Vit_D2_D3` (not a column on the server).
- **RecipeTagging:**
  - renamed `Recipe code` → `Recipe_Code` and `North ` → `North`;
  - removed `SubCategory_Name` and `MainCategory_Name`;
  - flags `1.0`/`0.0` → `1`/`0` (the code checks for "1");
  - `Portion weight (g)` `225.0` → `225`.
- **Recipes_ingredient:**
  - `Servings`, `No_of_servings` and `Ing_Id` `1.0` → `1`;
  - added `Pkey` (1…33524) and an empty `UID`.
- **IFCT_USDA:**
  - renamed nutrient columns to the server names (`Energy_ENERC_KJ` → `Energy.ENERC_KJ`, `VB12_mcg` → `VB12`, `TotalFolatesB9_FOLSUM_mcg` → `TotalFolatesB9.FOLSUM_?g`, …);
  - `No._of_Regions` left empty (not in the source);
  - not uploaded, because the server table has no such columns: Carbohydrate_g, Sodium_mg, VITE_mg, PhosphorusP_mg, PotassiumK_mg, Cholesterol_mg, Vit_D2_D3.

## How to upload
These are full replacements. Empty each table first, then import the CSV. Recipes_ingredient's `Pkey` is renumbered from 1, so don't append to the existing rows.

## Checked
- A004419 "Butter milk" → F2D is **correct**. It is a Tirunelveli buttermilk broth / mor kozhambu (curd + ash gourd + coconut + tamarind), not drinking buttermilk. Drinking buttermilk recipes (A002220, USDA000014, USDA000015) remain H1A.

## Still needs syncing separately (not in this folder)
`USER_Recipes_name_changed`, `Recipe_order` and `Rec_ADAM_yes_no` also hold recipe names and categories.
- The plan display names come from `USER_Recipes_name_changed`.
- Without updating these, the 504 renamed recipes keep their old names in plans, and the 25 recategorised recipes are inconsistent between tables.
