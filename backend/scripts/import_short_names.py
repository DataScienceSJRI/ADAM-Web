"""Print SQL that fills Recipe."Short_Name" from a CSV file.

    python3 scripts/import_short_names.py short_names.csv \
        | psql -v ON_ERROR_STOP=1 "$DATABASE_URL"

Columns: recipe_code and short_name; other columns are ignored. Codes that are not
in the Recipe table are skipped, and recipes not in the file keep what they had.
Run migrations/2026-12-27_recipe_short_names.sql first.
"""
import csv
import sys


def rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            code = r["recipe_code"].strip()
            name = " ".join(r["short_name"].split())
            if code and name:
                yield code, name


def main(path):
    out = csv.writer(sys.stdout, lineterminator="\n")
    print("begin;")
    print("create temp table incoming (recipe_code text primary key, short_name text) on commit drop;")
    print("copy incoming from stdin with (format csv);")
    out.writerows(rows(path))
    print("\\.")
    print("""update public."Recipe" r set "Short_Name" = i.short_name
  from incoming i where r."Recipe_Code" = i.recipe_code;
commit;""")


if __name__ == "__main__":
    main(sys.argv[1])
