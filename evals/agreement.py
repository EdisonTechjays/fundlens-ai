"""Judge vs human agreement per dimension (Week 3 Tuesday).

    .venv/bin/python evals/agreement.py --judge traces/evals/judge_<ts>.json   # uses evals/labels/tuesday_sheet.md

For each dimension: answers compared, % agreement, Cohen's kappa and every disagreement with both
sides' reasons. A judge_error counts as a disagreement (a judge that fails to answer is not agreeing).
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.judge import JUDGED_DIMENSIONS  # noqa: E402
from evals.label_sheet import SHEET, parse_sheet  # noqa: E402


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Binary Cohen's kappa for (human, judge) pass/fail pairs. None when undefined (chance agreement is 1)."""
    if not pairs:
        return None
    n = len(pairs)
    observed = sum(h == j for h, j in pairs) / n
    human_pass = sum(h == "pass" for h, _ in pairs) / n
    judge_pass = sum(j == "pass" for _, j in pairs) / n
    expected = human_pass * judge_pass + (1 - human_pass) * (1 - judge_pass)
    return None if expected >= 1 else round((observed - expected) / (1 - expected), 3)


def compare(human: dict, judged: list[dict]) -> dict:
    by_id = {j["id"]: j for j in judged}
    report = {}
    for dim in JUDGED_DIMENSIONS:
        compared, disagreements, judge_errors, pairs = 0, [], 0, []
        for cid, entry in human.items():
            label = entry["labels"].get(dim)
            verdict = (by_id.get(cid, {}).get("verdicts") or {}).get(dim)
            if label is None or verdict is None:
                continue
            compared += 1
            if verdict["verdict"] == "judge_error":
                judge_errors += 1
            else:
                pairs.append((label, verdict["verdict"]))
            if verdict["verdict"] != label:
                disagreements.append({"id": cid, "human": label, "judge": verdict["verdict"],
                                      "judge_reason": verdict.get("reason", ""), "human_note": entry.get("note", "")})
        agreed = compared - len(disagreements)
        report[dim] = {"compared": compared, "agreed": agreed,
                       "agreement_pct": round(100 * agreed / compared, 1) if compared else None,
                       "kappa": cohen_kappa(pairs), "judge_errors": judge_errors,
                       "human_pass": sum(h == "pass" for h, _ in pairs), "disagreements": disagreements}
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Judge vs human agreement")
    parser.add_argument("--judge", required=True, help="traces/evals/judge_<ts>.json")
    parser.add_argument("--sheet", default=str(SHEET))
    args = parser.parse_args()
    judge = json.loads(Path(args.judge).read_text())
    report = compare(parse_sheet(Path(args.sheet).read_text()), judge["judged"])
    print(f"Rubric {judge['rubric_version']} vs hand labels ({Path(args.sheet).name})")
    for dim, r in report.items():
        kappa = "n/a" if r["kappa"] is None else r["kappa"]
        print(f"  {dim:<13} agreed {r['agreed']}/{r['compared']} ({r['agreement_pct']}%)  kappa {kappa}  "
              f"judge errors {r['judge_errors']}")
        for d in r["disagreements"]:
            print(f"      {d['id']}: you {d['human']}, judge {d['judge']} — {d['judge_reason']}"
                  + (f" | your note: {d['human_note']}" if d["human_note"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
