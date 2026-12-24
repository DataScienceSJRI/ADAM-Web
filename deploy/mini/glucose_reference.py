"""Meal plans need the average glucose response per food subcategory, which
Functions_Base.build_recipe_master computes from DataModelling. That table holds
participants' meals and is not copied to the test server, so this writes the
averages alone, one row per subcategory, from a `supabase db dump` data.sql:
no participant ids, dates or single meals. The planner gets the same numbers.

    python3 -I glucose_reference.py path/to/data.sql > glucose_reference.sql

Standard library only. The output replaces whatever DataModelling holds.
"""

import math
import re
import sys
from collections import defaultdict

METRICS = ("Delta_Glucose", "TimeAbove160_pct")


def rows(path):
    columns = None
    with open(path, encoding="utf-8", newline="") as dump:
        for line in dump:
            line = line.rstrip("\n")
            if columns is None:
                header = re.match(r'COPY "public"\."DataModelling" \((.*)\) FROM stdin;', line)
                if header:
                    columns = [c.strip().strip('"') for c in header.group(1).split(",")]
            elif line == "\\.":
                return
            else:
                yield dict(zip(columns, (None if v == "\\N" else v for v in line.split("\t"))))


def number(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def averages(meals):
    """The same split and mean as build_recipe_master."""
    seen = defaultdict(lambda: {m: [] for m in METRICS})
    for meal in meals:
        for code in str(meal.get("Subcategories") or "").split("+"):
            code = code.strip().upper()
            if not code:
                continue
            for metric in METRICS:
                value = number(meal.get(metric))
                if value is not None:
                    seen[code][metric].append(value)
    return {c: {m: sum(v) / len(v) if v else None for m, v in by.items()} for c, by in seen.items()}


def quote(value):
    return "NULL" if value is None else "'" + str(value).replace("'", "''") + "'"


def main(path):
    table = averages(rows(path))
    if not table:
        sys.exit("No DataModelling rows in that file.")
    print("BEGIN;")
    print('DELETE FROM public."DataModelling";')
    for code, means in sorted(table.items()):
        values = ", ".join(quote(x) for x in (code, *(means[m] for m in METRICS)))
        print(f'INSERT INTO public."DataModelling" ("Subcategories", "Delta_Glucose", "TimeAbove160_pct") VALUES ({values});')
    print("COMMIT;")
    print(f"{len(table)} subcategories", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
