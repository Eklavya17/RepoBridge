"""Run the I1 end-to-end slice on every fixture with ground truth, for C0 and C2, and write a
summary table. Model replies are recorded (or replayed) so the run can be repeated exactly.

    uv run python testing/runners/run_end_to_end.py --record tests/cassettes/e2e_fixtures.json
    uv run python testing/runners/run_end_to_end.py --replay tests/cassettes/e2e_fixtures.json
    uv run python testing/runners/run_end_to_end.py --budgets 6000 frac:0.4 --contexts graph files

Planted bugs in real repositories (testing/planted/make_planted.py), with an API model:

    uv run python testing/runners/run_end_to_end.py --fixtures-dir testing/planted/cases \\
        --models openai:gpt-4o-mini --contexts graph traced --budgets 6000 --arms none

Budgets: a number is tokens; ``frac:X`` is X times the fixture's total code tokens (tight
budgets make a tiny repo behave like a large one, where not everything fits).
Results go to testing/results/e2e/<run-id>/ (gitignored).
"""

import argparse
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path

from repobridge.agents.llm import RecordingClient, ReplayClient, make_client
from repobridge.agents.repair import PriorAttempt
from repobridge.core import ids
from repobridge.evaluation.tokens import count_tokens
from repobridge.pipeline.thin_slice import run_thin_slice

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "testing" / "fixtures"
SNAP = ids.make_snapshot("a" * 40)


def node_id(test_qualname: str) -> str:
    """``tests.test_x.test_y`` -> ``tests/test_x.py::test_y`` (also ``Class.test_y``)."""
    parts = test_qualname.split(".")
    return "/".join(parts[:2]) + ".py::" + "::".join(parts[2:])


def repo_tokens(repo: Path) -> int:
    return sum(count_tokens(p.read_text(encoding="utf-8")) for p in repo.rglob("*.py"))


def resolve_budget(spec: str, repo: Path) -> int:
    if spec.startswith("frac:"):
        return max(1, round(repo_tokens(repo) * float(spec[5:])))
    return int(spec)


def clients_for(models: list[str], record: str | None, replay: str | None):
    out = []
    for spec in models:
        model = spec.split(":", 1)[1] if spec.startswith(("openai:", "ollama:")) else spec
        if replay:
            out.append(ReplayClient(replay, model=model))
        else:
            c = make_client(spec)
            out.append(RecordingClient(c, record) if record else c)
    return out


def planted_wrong_prior(gt: dict) -> PriorAttempt:
    """A plausible but wrong earlier diagnosis: the crash site, or, if the crash site is the
    test or the root cause, the nearest required non-test entity that is not the root cause.
    Shown to the larger model alone, to measure how much a bad handoff pulls it off course."""
    root = gt["root_cause"]["entity"]
    candidates = [gt["task"].get("crash_site", ""), *gt.get("required_entities", [])]
    wrong = next(c for c in candidates if c and c != root and not c.startswith("tests."))
    return PriorAttempt(
        model="earlier model",
        root_cause=wrong,
        explanation=f"`{wrong.rsplit('.', 1)[-1]}` gets a bad value and does not handle it, "
        "so the error starts here.",
        edits=(),
        outcome="the edit could not be applied: search text found 0 times",
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--fixtures", nargs="*")
    ap.add_argument(
        "--fixtures-dir", type=Path, default=FIXTURES, help="folder of <case>/ground_truth.toml"
    )
    ap.add_argument("--contexts", nargs="*", default=["graph", "files"])
    ap.add_argument("--budgets", nargs="*", default=["6000", "frac:0.4"])
    ap.add_argument("--models", nargs="*", default=["qwen2.5:1.5b", "gemma4:e4b"])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--record")
    g.add_argument("--replay")
    ap.add_argument("--depth", type=int, default=6, help="feeder depth for the graph pack")
    ap.add_argument(
        "--no-name-match", action="store_true", help="exact call resolution only (as in I1)"
    )
    ap.add_argument(
        "--arms",
        nargs="*",
        default=["none"],
        choices=["none", "diagnosis", "planted"],
        help="none: no handoff; diagnosis: failed attempts are shown to the next model; "
        "planted: the largest model alone, shown a deliberately wrong earlier diagnosis",
    )
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)

    out = args.out or ROOT / "testing" / "results" / "e2e" / datetime.now().strftime(
        "%Y%m%d-%H%M%S"
    )
    out.mkdir(parents=True, exist_ok=True)
    clients = clients_for(args.models, args.record, args.replay)
    rows = []
    for gt_path in sorted(args.fixtures_dir.glob("*/ground_truth.toml")):
        name = gt_path.parent.name
        if args.fixtures and name not in args.fixtures:
            continue
        gt = tomllib.loads(gt_path.read_text(encoding="utf-8"))
        repo = gt_path.parent / "repo"
        test = gt["task"].get("node_id") or node_id(gt["task"]["test"])
        for spec in args.budgets:
            budget = resolve_budget(spec, repo)
            for context, arm in [(c, a) for c in args.contexts for a in args.arms]:
                suffix = "" if arm == "none" else f"__{arm}"
                rec = run_thin_slice(
                    repo,
                    test,
                    clients[-1:] if arm == "planted" else clients,
                    context=context,
                    budget=budget,
                    snapshot=SNAP,
                    out_dir=out / "runs",
                    run_id=f"{name}__{context}__{spec.replace(':', '')}{suffix}",
                    ground_truth=gt,
                    depth=args.depth,
                    name_match=not args.no_name_match,
                    handoff="diagnosis" if arm == "diagnosis" else "none",
                    planted_prior=planted_wrong_prior(gt) if arm == "planted" else None,
                )
                sc = rec.get("score", {})
                first = (rec.get("attempts") or [{}])[0]
                row = {
                    "fixture": name,
                    "arm": arm,
                    "first_named": first.get("score", {}).get("root_cause_named", False),
                    "attempts": len(rec.get("attempts") or []),
                    "followed_prior": any(
                        a.get("followed_prior") for a in rec.get("attempts") or []
                    ),
                    "planted": rec.get("planted_prior"),
                    "context": {"graph": "C2", "traced": "C2T", "files": "C0", "files_tb": "C0p"}[
                        context
                    ],
                    "trace_origin": rec.get("trace", {}).get("origin", ""),
                    "trace_calls": rec.get("trace", {}).get("calls", 0),
                    "budget": spec,
                    "budget_tokens": budget,
                    "pack_tokens": rec.get("pack", {}).get("tokens_est", 0),
                    "root_cause_in_pack": gt["root_cause"]["entity"]
                    in rec.get("pack", {}).get("items", [])
                    or any(
                        i.endswith(".py")
                        and gt["root_cause"]["entity"].startswith(
                            i.removesuffix(".py").replace("/", ".")
                        )
                        for i in rec.get("pack", {}).get("items", [])
                    ),
                    "resolved": rec.get("resolved", False),
                    "model_used": rec.get("model_used"),
                    "root_cause_named": sc.get("root_cause_named", False),
                    "root_cause_touched": sc.get("root_cause_touched", False),
                    "crash_site_only": sc.get("crash_site_only", False),
                    "prompt_tokens": rec.get("llm", {}).get("prompt_tokens", 0),
                    "completion_tokens": rec.get("llm", {}).get("completion_tokens", 0),
                    "model_seconds": rec.get("llm", {}).get("seconds", 0),
                    "status": rec.get("status"),
                }
                rows.append(row)
                # Written after every row, so a run that is stopped part way keeps its results.
                (out / "summary.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
                print(
                    f"{name:<20} {row['context']} {spec:<9} {arm:<9} "
                    f"pack={row['pack_tokens']:>4} "
                    f"rc_in_pack={'Y' if row['root_cause_in_pack'] else 'n'} "
                    f"resolved={'Y' if row['resolved'] else 'n'} "
                    f"named={'Y' if row['root_cause_named'] else 'n'} "
                    f"touched={'Y' if row['root_cause_touched'] else 'n'} "
                    f"followed_prior={'Y' if row['followed_prior'] else 'n'} "
                    f"({row['model_used']}, {row['status']})",
                    flush=True,
                )
    (out / "summary.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"wrote {len(rows)} rows to {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
