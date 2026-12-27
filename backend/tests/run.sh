#!/usr/bin/env bash
# Runs the backend tests from a throwaway copy with networking blocked, so a
# stray setting can never reach a real database.
#
#   tests/run.sh                        run everything
#   tests/run.sh --save passed.txt      also record which tests passed
#   tests/run.sh --against passed.txt   fail if any of those no longer passes
#
# PYTHON=/path/to/python picks the interpreter. Extra arguments go to pytest.
set -euo pipefail

save="" against=""
while [ $# -gt 0 ]; do
  case "$1" in
    --save) save="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"; shift 2 ;;
    --against) against="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"; shift 2 ;;
    *) break ;;
  esac
done

cd "$(dirname "$0")/.."   # backend/
python="${PYTHON:-python3}"
python="$(command -v "$python")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# What git knows about or would add; never .env files.
git ls-files -co --exclude-standard . | grep -vE '(^|/)\.env' | while IFS= read -r f; do
  [ -f "$f" ] && printf '%s\n' "$f"
done | tar -cf - -T - | tar -xf - -C "$work"
# One fixture is git-ignored; without it its cases silently disappear.
[ -d tests/fixtures ] && mkdir -p "$work/tests/fixtures" && cp -R tests/fixtures/. "$work/tests/fixtures/"

offline=()
if command -v sandbox-exec >/dev/null; then
  offline=(sandbox-exec -p '(version 1)(allow default)(deny network*)')
elif unshare -rn true 2>/dev/null; then
  offline=(unshare -rn)
else
  echo "warning: cannot block the network here; relying on tests/conftest.py" >&2
fi

status=0
(cd "$work" && env -i PATH="$PATH" HOME="$work" PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 \
  ${offline[@]+"${offline[@]}"} "$python" -m pytest -q -p no:cacheprovider -W ignore::DeprecationWarning \
  --junitxml="$work/junit.xml" "$@") || status=$?

if [ -n "$save$against" ]; then
  "$python" - "$work/junit.xml" "$save" "$against" <<'PY' || status=1
import sys, xml.etree.ElementTree as ET
report, save, against = sys.argv[1:4]
passed = sorted(
    f'{case.get("classname")}::{case.get("name")}' for case in ET.parse(report).getroot().iter("testcase")
    if not any(case.find(tag) is not None for tag in ("failure", "error", "skipped"))
)
if save:
    open(save, "w").write("\n".join(passed) + "\n")
    print(f"recorded {len(passed)} passing tests")
if against:
    before = set(open(against).read().split("\n")) - {""}
    lost = sorted(before - set(passed))
    print(f"of {len(before)} tests that passed before, {len(before) - len(lost)} still pass")
    for name in lost:
        print("  no longer passes:", name)
    sys.exit(1 if lost else 0)
PY
fi
exit $status
