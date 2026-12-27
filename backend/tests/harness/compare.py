"""Says how two code trees differ, scenario by scenario, and whether it was expected.

    python compare.py base.jsonl.gz new.jsonl.gz --fixes [--report out.md]

--fixes is for comparing across the fixes of 26 December 2026 (allergy families,
"Eggtarian", fail closed, vegan and unknown diet words) and the boiled egg name
fix: any difference in a scenario none of them applies to is reported as UNEXPLAINED, and the exit code
is 1.
"""
from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

from invariants import diet_of

# Diet words the code before the fixes already understood
OLD_WORDS = {"veg", "non veg", "vegan", "eggatarian", "ovo veg"}


SOLVER = "same problem, different result (solver timing)"
# differences that do not show the code asking the solver a different question
HARMLESS = ("same problem, different order", SOLVER)


def load(path: str) -> dict:
    with gzip.open(path, "rt") as handle:
        return {row["id"]: row for row in map(json.loads, handle)}


def fixes_that_apply(meta: dict) -> list:
    word = " ".join(str(meta.get("diet") or "").split()).lower()
    out = []
    # An old ingredient id is matched exactly, as before: no difference expected.
    if meta.get("allergy_codes") and not meta.get("allergy_ing_only"):
        out.append("allergy")
    if word and word not in OLD_WORDS:
        out.append("diet word")
    if diet_of(word) == "vegan":
        out.append("vegan")
    if meta.get("broken"):
        out.append("failed lookup")
    if meta.get("restrictions_only"):
        out.append("old diet column")
    return out


def difference(a: dict, b: dict) -> str | None:
    """None when the two runs are the same."""
    pa, pb = a.get("problem") or {}, b.get("problem") or {}
    if a["mode"] == "solve" and pa.get("canonical") and pa.get("canonical") == pb.get("canonical") and (
            a["outcome"] != b["outcome"] or a.get("final_menu") != b.get("final_menu")):
        return SOLVER  # the code asked the same question; a timed solve answered it differently
    if a["outcome"] != b["outcome"]:
        return f"outcome {a['outcome']} -> {b['outcome']}"
    if pa.get("canonical") != pb.get("canonical"):
        lost, new = set(pa.get("pool", [])) - set(pb.get("pool", [])), set(pb.get("pool", [])) - set(pa.get("pool", []))
        if lost or new:
            return f"candidates -{len(lost)} +{len(new)}"
        return "same candidates, different constraints"
    if pa.get("strict") != pb.get("strict"):
        return "same problem, different order"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("new")
    parser.add_argument("--fixes", action="store_true")
    parser.add_argument("--report")
    args = parser.parse_args()
    base, new = load(args.base), load(args.new)
    shared = sorted(set(base) & set(new))

    lines = [f"# {Path(args.base).name} -> {Path(args.new).name}", "",
             f"Scenarios compared: {len(shared)} (only in one file: {len(set(base) ^ set(new))})", ""]
    same, groups, unexplained = 0, Counter(), []
    narrowed, widened, refusals = Counter(), [], Counter()
    unaffected = unaffected_same = 0
    examples = defaultdict(list)
    for key in shared:
        change = difference(base[key], new[key])
        why = fixes_that_apply(new[key]["meta"]) if args.fixes else []
        boiled = [((row.get("problem") or {}).get("egg") or {}).get("boiled") for row in (base[key], new[key])]
        if args.fixes and None not in boiled and boiled[0] != boiled[1]:
            why.append("boiled egg")
        before, after = base[key].get("kept"), new[key].get("kept")
        if before and after:  # which recipes survive the filters
            old_set, new_set = int(before, 16), int(after, 16)
            if new_set & ~old_set:
                widened.append(f"{key}: {bin(new_set & ~old_set).count('1')} recipes")
            if old_set & ~new_set:
                narrowed[", ".join(why) or "no fix"] += 1
        if new[key]["outcome"] == "refused":
            said = next((s for s in new[key].get("statuses", []) if s.startswith("error")), "")
            refusals[(", ".join(why) or "no fix", said[:110])] += 1
        if args.fixes and not why:
            unaffected += 1
            unaffected_same += change is None or change in HARMLESS
        if change is None:
            same += 1
            continue
        kind = change.split(" -")[0] if change.startswith("candidates") else change
        label = (", ".join(why) or ("no fix" if change in HARMLESS else "UNEXPLAINED")) if args.fixes else "-"
        groups[(label, kind)] += 1
        examples[(label, kind)].append(f"{key}: {change}")
        if args.fixes and not why and change not in HARMLESS:
            unexplained.append(f"{key}: {change}")

    lines.append(f"Identical: {same}")
    if args.fixes:
        lines.append(f"Scenarios no fix applies to: {unaffected}; same optimisation problem in {unaffected_same}")
        lines.append(f"UNEXPLAINED differences: {len(unexplained)}")
    lines += ["", "| fixes that apply | difference | scenarios | e.g. |", "|---|---|---|---|"]
    for (label, kind), count in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| {label} | {kind} | {count} | {examples[(label, kind)][0]} |")

    lines += ["", "## Recipes surviving the filters", "",
              f"Scenarios where the new tree keeps a recipe the base dropped: {len(widened)}"
              + (f" (e.g. {widened[0]})" if widened else ""),
              "Scenarios where the new tree drops more: "
              + (", ".join(f"{why}: {n}" for why, n in sorted(narrowed.items())) or "none")]
    lines += ["", "## Refusals in the new tree", "", "| fixes that apply | status | scenarios |", "|---|---|---|"]
    lines += [f"| {why} | {said} | {n} |" for (why, said), n in sorted(refusals.items(), key=lambda kv: -kv[1])]

    lines += ["", "## Invariant violations (scenarios with at least one, strong / possible)", "",
              "| check | base | new | new: e.g. |", "|---|---|---|---|"]
    tallies = []
    for rows in (base, new):
        tally, sample = defaultdict(Counter), {}
        for key in shared:
            for check, strength in {(v["check"], v["strength"]) for v in rows[key]["violations"]}:
                tally[check][strength] += 1
            for v in rows[key]["violations"]:
                if v["strength"] == "strong":
                    sample.setdefault(v["check"], f"{key}: {v['detail']}")
        tallies.append((tally, sample))
    for check in sorted(set(tallies[0][0]) | set(tallies[1][0])):
        a, b = tallies[0][0][check], tallies[1][0][check]
        lines.append(f"| {check} | {a['strong']} / {a['possible']} | {b['strong']} / {b['possible']} "
                     f"| {tallies[1][1].get(check, '')} |")

    lines += ["", "## Outcomes", "", "| outcome | base | new |", "|---|---|---|"]
    counts = [Counter(rows[k]["outcome"] for k in shared) for rows in (base, new)]
    for outcome in sorted(set(counts[0]) | set(counts[1])):
        lines.append(f"| {outcome} | {counts[0][outcome]} | {counts[1][outcome]} |")
    if unexplained:
        lines += ["", "## UNEXPLAINED", ""] + [f"- {line}" for line in unexplained[:50]]

    text = "\n".join(lines) + "\n"
    print(text)
    if args.report:
        Path(args.report).write_text(text)
    return 1 if unexplained else 0


if __name__ == "__main__":
    raise SystemExit(main())
