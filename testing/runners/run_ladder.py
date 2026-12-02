"""Run the context-only ladder on fixtures and write one JSON file per (fixture, run).

    uv run python testing/runners/run_ladder.py                       # all fixtures, C0-C2
    uv run python testing/runners/run_ladder.py --runs C0 C1 --budget-frac 0.4
    uv run python testing/runners/run_ladder.py --fixtures cross_file_none --budget 300

Budget: every run in one invocation gets the *same* token budget. Fixtures are small, so by
default the budget is a fraction of the fixture's total tokens (``--budget-frac``); an absolute
``--budget`` overrides it. Results go to testing/results/ladder/<run-id>/ (gitignored).
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from repobridge.evaluation import load_fixture, score_pack
from repobridge.evaluation.builders import BUILDERS

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "testing" / "fixtures"
RESULTS = ROOT / "testing" / "results" / "ladder"


def fixture_dirs(names: list[str] | None) -> list[Path]:
    found = sorted(p for p in FIXTURES.iterdir() if (p / "ground_truth.toml").exists())
    if names:
        found = [p for p in found if p.name in names]
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--fixtures", nargs="*", help="fixture names (default: all with ground truth)")
    ap.add_argument("--runs", nargs="*", default=["C0", "C1", "C2"], choices=sorted(BUILDERS))
    ap.add_argument("--budget", type=int, help="absolute token budget for every run")
    ap.add_argument("--budget-frac", type=float, default=0.4, help="budget as a fraction of repo")
    ap.add_argument("--out", type=Path, help="output directory")
    args = ap.parse_args(argv)

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = args.out or RESULTS / run_id
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for fdir in fixture_dirs(args.fixtures):
        fx = load_fixture(fdir)
        budget = args.budget or max(1, round(fx.repo_tokens() * args.budget_frac))
        for run in args.runs:
            t0 = time.perf_counter()
            try:
                pack = BUILDERS[run](fx, budget)
            except NotImplementedError as exc:
                print(f"{fx.name:<20} {run}: skipped ({exc})", file=sys.stderr)
                continue
            row = score_pack(pack, fx)
            row["repo_tokens"] = fx.repo_tokens()
            row["build_seconds"] = round(time.perf_counter() - t0, 4)
            row["pack"] = pack.to_dict()
            (out / f"{fx.name}__{run}.json").write_text(json.dumps(row, indent=1))
            rows.append(row)
            print(
                f"{fx.name:<20} {run}: recall={row['recall']:.2f} "
                f"precision={row['precision']:.2f} root_cause={row['root_cause_bucket'] or 'missing'} "
                f"tokens={row['tokens_used']}/{budget}"
            )
    (out / "run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "runs": args.runs,
                "budget": args.budget,
                "budget_frac": args.budget_frac,
                "results": len(rows),
            },
            indent=1,
        )
    )
    print(f"wrote {len(rows)} results to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
