"""Runs many people through one code tree, in parallel, one JSON line each.

    python sweep.py --tree TREE --catalogue catalogue.pkl --mode fingerprint --out a.jsonl.gz

See README.md.
"""
from __future__ import annotations

import argparse
import gzip
import json
import multiprocessing
import os
import pickle
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

_worker: dict = {}


def _start(tree: str, catalogue_path: str, time_limit: int | None) -> None:
    import invariants
    import runner
    import scenarios

    with open(catalogue_path, "rb") as handle:
        catalogue = pickle.load(handle)
    harness = runner.Harness(tree, catalogue, time_limit=time_limit)
    harness.loader.time = type("NoWait", (), {"monotonic": staticmethod(time.monotonic),
                                              "sleep": staticmethod(lambda *_: None)})
    _worker.update(harness=harness, oracle=invariants.Oracle(catalogue, harness.codes), check=invariants.check,
                   handmade=scenarios.overrides(harness.tree))


def _one(job: tuple) -> dict:
    scenario, mode = job
    harness = _worker["harness"]
    if scenario["broken"]:
        harness.loader._cache.clear()  # or the cached copy hides the failed read
    result = harness.run(scenario, mode)
    if scenario["broken"]:
        harness.loader._cache.clear()
    try:
        judged = _worker["check"](_worker["oracle"], scenario, result, _worker["handmade"])
    except Exception as exc:  # a fault in the harness must show, not vanish
        judged = {"violations": [{"check": "harness_error", "detail": repr(exc), "strength": "strong"}], "info": []}
    result.update(meta=scenario["meta"], **judged)
    return result


def scenarios_for(args) -> list:
    import runner
    import scenarios

    with open(args.catalogue, "rb") as handle:
        catalogue = pickle.load(handle)
    if args.people:
        with open(args.people, "rb") as handle:
            people = scenarios.from_export(pickle.load(handle), scenarios.Catalogue(catalogue).food_codes,
                                           scenarios.override_ids(runner._backend_dir(args.tree)))
    else:
        people = scenarios.build(catalogue, runner._backend_dir(args.tree), args.random, args.seed)
    if args.groups:
        people = [p for p in people if p["id"].rstrip("0123456789") in args.groups.split(",")]
    if args.ids:
        wanted = set(Path(args.ids).read_text().split())
        people = [p for p in people if p["id"] in wanted]
    if args.every > 1:
        people = people[:: args.every]
    return people


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, help="repo root or backend directory of the code to run")
    parser.add_argument("--catalogue", required=True)
    parser.add_argument("--people", help="people.pkl: replay real participants instead of made-up ones")
    parser.add_argument("--mode", choices=("fingerprint", "solve", "swap"), default="fingerprint",
                        help="swap: only what services/replacement.py would offer (no plan)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--random", type=int, default=1500, help="size of the random group")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--groups", help="comma separated, e.g. core,override")
    parser.add_argument("--ids", help="file of scenario ids to run")
    parser.add_argument("--every", type=int, default=1, help="keep every Nth scenario")
    parser.add_argument("--time-limit", type=int, help="cap each CBC solve, seconds (production: 600)")
    args = parser.parse_args()

    if os.environ.get("PYTHONHASHSEED") != "0":  # set iteration order shapes the problem
        os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})

    people = scenarios_for(args)
    workers = min(args.workers, max(1, len(people)))
    print(f"{len(people)} scenarios, {workers} workers, mode {args.mode}", flush=True)
    started, outcomes, violations = time.time(), Counter(), Counter()
    context = multiprocessing.get_context("spawn")
    with gzip.open(args.out, "wt") as out, context.Pool(
            workers, _start, (args.tree, args.catalogue, args.time_limit), maxtasksperchild=200) as pool:
        jobs = ((p, args.mode) for p in people)
        for done, result in enumerate(pool.imap_unordered(_one, jobs), 1):
            out.write(json.dumps(result, default=str, separators=(",", ":")) + "\n")
            outcomes[result["outcome"]] += 1
            violations.update({v["check"] for v in result["violations"] if v["strength"] == "strong"})
            if done % 100 == 0 or done == len(people):
                out.flush()
                print(f"  {done}/{len(people)}  {time.time() - started:.0f}s  {dict(outcomes)}", flush=True)
    print("outcomes:", dict(outcomes))
    print("scenarios with a strong violation, by check:", dict(violations.most_common()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
