"""Judges saved results again, after invariants.py has changed, without re-running the planner.

    python rejudge.py --tree TREE --catalogue catalogue.pkl [--people people.pkl]
                      [--swap swap.jsonl.gz] results.jsonl.gz ...

Rewrites each results file in place. --tree, --catalogue, --people, --random and
--seed must be what the sweep was given, so the same people are rebuilt. --swap
takes the swap path's lists from a `--mode swap` run of the same tree.
"""
from __future__ import annotations

import argparse
import gzip
import json
import pickle
from collections import Counter

import invariants
import runner
import scenarios


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="+")
    parser.add_argument("--tree", required=True)
    parser.add_argument("--catalogue", required=True)
    parser.add_argument("--people")
    parser.add_argument("--swap")
    parser.add_argument("--random", type=int, default=1500)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    with open(args.catalogue, "rb") as handle:
        catalogue = pickle.load(handle)
    tree = runner._backend_dir(args.tree)
    if args.people:
        with open(args.people, "rb") as handle:
            people = scenarios.from_export(pickle.load(handle), scenarios.Catalogue(catalogue).food_codes,
                                           scenarios.override_ids(tree))
    else:
        people = scenarios.build(catalogue, tree, args.random, args.seed)
    people = {p["id"]: p for p in people}
    oracle = invariants.Oracle(catalogue, runner.recipe_codes(catalogue))
    handmade = scenarios.overrides(tree)
    swaps = {}
    if args.swap:
        with gzip.open(args.swap, "rt") as handle:
            swaps = {row["id"]: row.get("swap_kept") for row in map(json.loads, handle)}
    for path in args.results:
        with gzip.open(path, "rt") as handle:
            rows = [json.loads(line) for line in handle]
        for row in rows:
            if row["id"] in swaps:
                row["swap_kept"] = swaps[row["id"]]
            row.update(invariants.check(oracle, people[row["id"]], row, handmade))
        with gzip.open(path, "wt") as handle:
            handle.writelines(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
        tally = Counter()
        for row in rows:
            tally.update({v["check"] for v in row["violations"] if v["strength"] == "strong"})
        print(path, len(rows), "scenarios; with a strong violation:", dict(tally.most_common()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
