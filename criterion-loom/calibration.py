"""Evaluate the separately maintained corpus against the selected installation."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve().parent
    # Isolated Python (-I) does not add the suite directory to sys.path.
    sys.path.insert(0, str(here))
    from workflow_tests.evaluation import evaluate_fixture_tree
    from workflow_tests.metamorphic import evaluate_metamorphic

    expected = json.loads((here / "suite.json").read_bytes())
    fixtures = evaluate_fixture_tree(include_passed=False)
    meta = evaluate_metamorphic()
    invariance = meta.get("invariance", {})
    sensitivity = meta.get("sensitivity", {})
    ok = (
        fixtures["failed"] == 0
        and fixtures["total"] == fixtures["passed"] == expected["fixture_count"] > 0
        and meta["passed"]
        and invariance.get("checked")
        == invariance.get("stable")
        == expected["invariance_count"]
        > 0
        and sensitivity.get("asserted_rule_count")
        == expected["sensitivity_rule_count"]
        > 0
    )
    print(
        json.dumps(
            {"ok": ok, "fixtures": fixtures, "metamorphic": meta}, ensure_ascii=True
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
