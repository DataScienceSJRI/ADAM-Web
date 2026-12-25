"""Print SQL that reloads recipe_alternate_names from one or more CSV files.

    python3 scripts/import_recipe_names.py names.csv data/extra_recipe_names.csv \
        | psql -v ON_ERROR_STOP=1 "$DATABASE_URL"

Columns: "Recipe code", "Recipe Name" (the source title, may be empty) and
"Alternate Names" ("/" separated). Rows for the same code are merged. Codes that
are not in the Recipe table are skipped. The table is replaced, so pass every file.
The running backend picks the change up within ten minutes.
"""
import csv
import sys


def rows(paths):
    seen = set()
    for path in paths:
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                code = r["Recipe code"].strip()
                entries = [(r.get("Recipe Name") or "", True)]
                entries += [(n, False) for n in (r.get("Alternate Names") or "").split("/")]
                for name, is_title in entries:
                    name = " ".join(name.split())
                    if code and name and (code, name.lower(), is_title) not in seen:
                        seen.add((code, name.lower(), is_title))
                        yield code, name, "t" if is_title else "f"


def main(paths):
    out = csv.writer(sys.stdout, lineterminator="\n")
    print("begin;")
    print("create temp table incoming (n serial, recipe_code text, name text, is_title boolean) on commit drop;")
    print("copy incoming (recipe_code, name, is_title) from stdin with (format csv);")
    out.writerows(rows(paths))
    print("\\.")
    print("""delete from public.recipe_alternate_names;
insert into public.recipe_alternate_names (recipe_code, source_title, names)
  select i.recipe_code,
         max(i.name) filter (where i.is_title),
         coalesce(array_agg(i.name order by i.n) filter (where not i.is_title), '{}')
  from incoming i join public."Recipe" r on r."Recipe_Code" = i.recipe_code
  group by i.recipe_code;
commit;""")


if __name__ == "__main__":
    main(sys.argv[1:])
