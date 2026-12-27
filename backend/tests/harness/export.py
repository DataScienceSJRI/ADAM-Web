"""Turns a `supabase db dump` into two pickles the harness can load.

    python export.py DUMP_DIR OUT_DIR

DUMP_DIR holds schema.sql and data.sql (data made with --use-copy).

catalogue.pkl  food tables only, identifying columns removed. Safe to copy to
               another machine.
people.pkl     participant tables. Health data: keep it on the machine that
               holds the dump, never commit or copy it.

Values are converted by column type so that tests/fake_db.FakeDB hands the code
what PostgREST would. Only row counts are printed.
"""
import json
import pickle
import re
import sys
from pathlib import Path

# table -> columns to leave out (None keeps all), or ("only", [...]) to keep a few
CATALOGUE = {
    "Recipe": None,
    "RecipeTagging": None,
    "SubCategory": None,
    "SubCategory_Onboarding": None,
    # Holds one row per study subject per meal; the planner reads only these three.
    "DataModelling": ("only", ["Subcategories", "Delta_Glucose", "TimeAbove160_pct"]),
    "BaseEar": None,
    "BaseTul": None,
    "Main1_Main2_Mapping Subcategory": None,
    "Rec_ADAM_yes_no": None,
    "SubCategory_foods_GI_GL": None,
    "Recipes_ingredient": ["UID"],
    "USER_Recipes_name_changed": None,
    "Millet_Recipes": None,
    "Recipe_order": None,
    "Nonveg_Options": None,
    "IFCT_USDA": None,
    "MainCategory": None,
    "cuisine_dishes": None,
    "low_cal_options": None,
}

# Free text, pictures and contact details are never needed to plan a meal.
PEOPLE = {
    "BE_Basic_Details": None,
    "BE_Onboarding_Sessions": None,
    "BE_Preference_onboarding": None,
    "BE_Preference_onboarding_details": None,
    "DietRecall": ["Food_Name", "R_desc", "image_url_pre", "image_url_post", "notes"],
    "Recommendation": None,
    "Recipes_LU": None,
    "Usual_Portion_Size_Answers": None,
    "UserRoles": ["display_name", "coordinator_id"],
}

_ESCAPES = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\"}


def _unescape(text: str) -> str:
    if "\\" not in text:
        return text

    def one(match):
        body = match.group(1)
        if body[0] in "01234567":
            return chr(int(body, 8))
        if body[0] == "x" and len(body) > 1:
            return chr(int(body[1:], 16))
        return _ESCAPES.get(body, body)

    return re.sub(r"\\([0-7]{1,3}|x[0-9A-Fa-f]{1,2}|.)", one, text)


def _array(text: str) -> list:
    inner = text[1:-1]
    if not inner:
        return []
    items = re.findall(r'"((?:[^"\\]|\\.)*)"|([^,]+)', inner)
    return [re.sub(r"\\(.)", r"\1", quoted) if quoted or not bare else (None if bare == "NULL" else bare)
            for quoted, bare in items]


def _timestamp(text: str) -> str:
    text = text.replace(" ", "T", 1)
    return re.sub(r"([+-]\d\d)$", r"\1:00", text)


def column_types(schema: str) -> dict:
    tables = {}
    for name, body in re.findall(
            r'CREATE TABLE IF NOT EXISTS "public"\."([^"]+)" \((.*?)\n\);', schema, re.S):
        tables[name] = dict(re.findall(r'^\s+"([^"]+)" ([^\n]*?),?$', body, re.M))
    return tables


def converter(sql_type: str):
    sql_type = sql_type.split(" DEFAULT ")[0].split(" NOT NULL")[0].strip().lower()
    if sql_type.endswith("[]"):
        return _array
    if sql_type.startswith(("bigint", "integer", "smallint")):
        return int
    if sql_type.startswith(("numeric", "double precision", "real")):
        return float
    if sql_type.startswith("boolean"):
        return lambda v: v == "t"
    if sql_type.startswith(("json", '"json')):
        return json.loads
    if sql_type.startswith("timestamp"):
        return _timestamp
    return str


def read_tables(data_sql: Path, types: dict, wanted: dict) -> dict:
    tables, current = {}, None
    header = re.compile(r'^COPY "public"\."([^"]+)" \((.*)\) FROM stdin;')
    with data_sql.open(encoding="utf-8") as lines:
        for line in lines:
            if current is None:
                match = header.match(line)
                if match and match.group(1) in wanted:
                    name = match.group(1)
                    columns = re.findall(r'"([^"]+)"', match.group(2))  # names may hold commas
                    rule = wanted[name]
                    if isinstance(rule, tuple):
                        keep = [c for c in columns if c in rule[1]]
                    else:
                        keep = [c for c in columns if c not in (rule or [])]
                    converters = {c: converter(types[name][c]) for c in keep}
                    current = (name, columns, keep, converters)
                    tables[name] = []
                continue
            if line.startswith("\\."):
                current = None
                continue
            name, columns, keep, converters = current
            values = dict(zip(columns, line.rstrip("\n").split("\t")))
            tables[name].append(
                {c: None if values[c] == "\\N" else converters[c](_unescape(values[c])) for c in keep})
    return tables


def main(dump_dir: str, out_dir: str) -> None:
    dump, out = Path(dump_dir), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    types = column_types((dump / "schema.sql").read_text(encoding="utf-8"))
    for filename, wanted in (("catalogue.pkl", CATALOGUE), ("people.pkl", PEOPLE)):
        tables = read_tables(dump / "data.sql", types, wanted)
        missing = sorted(set(wanted) - set(tables))
        target = out / filename
        with target.open("wb") as handle:
            pickle.dump(tables, handle, protocol=4)
        target.chmod(0o600)
        print(filename, {name: len(rows) for name, rows in sorted(tables.items())})
        if missing:
            print(filename, "not in dump:", missing)


if __name__ == "__main__":
    main(*sys.argv[1:3])
