"""`repobridge run`: run the I1 thin slice on one failing test."""

import argparse
import json
import sys
import tomllib
from pathlib import Path

from repobridge.agents.llm import RecordingClient, ReplayClient, make_client
from repobridge.core import ids
from repobridge.pipeline.thin_slice import run_thin_slice


def cmd_run(args: argparse.Namespace) -> int:
    specs = [args.model, *(args.escalate_to or [])]
    clients = []
    for spec in specs:
        model = spec.split(":", 1)[1] if spec.startswith(("openai:", "ollama:")) else spec
        if args.replay:
            clients.append(ReplayClient(args.replay, model=model))
        else:
            client = make_client(spec, num_ctx=args.num_ctx)
            clients.append(RecordingClient(client, args.record) if args.record else client)
    snapshot = ids.make_snapshot(args.snapshot) if args.snapshot else None
    gt_path = (
        Path(args.ground_truth)
        if args.ground_truth
        else Path(args.repo).parent / "ground_truth.toml"
    )
    ground_truth = tomllib.loads(gt_path.read_text(encoding="utf-8")) if gt_path.is_file() else None
    record = run_thin_slice(
        args.repo,
        args.test,
        clients,
        context=args.context,
        budget=args.budget,
        depth=args.depth,
        handoff=args.handoff,
        snapshot=snapshot,
        out_dir=args.out,
        ground_truth=ground_truth,
    )
    if args.json:
        print(json.dumps(record, indent=1))
    else:
        print(f"status:     {record['status']}")
        print(f"error:      {record.get('failure', {}).get('error', '-')}")
        print(f"anchors:    {', '.join(a or '?' for a in record.get('anchors', [])) or '-'}")
        pack = record.get("pack", {})
        print(
            f"pack:       {len(pack.get('items', []))} items, ~{pack.get('tokens_est', 0)} tokens"
        )
        for a in record.get("attempts", []):
            print(f"attempt {a['n']}:  {a['model']}: {a['status']}")
        print(f"root cause: {record.get('root_cause_predicted', '-')}")
        print(f"patched:    {', '.join(record.get('patch_files', [])) or '-'}")
        if "score" in record:
            sc = record["score"]
            where = (
                "root cause"
                if sc["root_cause_touched"]
                else ("crash site only" if sc["crash_site_only"] else "elsewhere")
            )
            print(
                f"score:      root cause named: {'yes' if sc['root_cause_named'] else 'no'}; "
                f"patch at: {where} ({', '.join(sc['patched_entities']) or '-'})"
            )
        llm = record.get("llm", {})
        print(
            f"llm:        {llm.get('prompt_tokens', 0)} in / {llm.get('completion_tokens', 0)} out, "
            f"{llm.get('seconds', 0)}s"
        )
        if record.get("error"):
            print(f"detail:     {record['error']}")
        if record.get("out_dir"):
            print(f"saved:      {record['out_dir']}")
    return 0 if record.get("resolved") else 1


def add_run_command(sub) -> None:
    p = sub.add_parser("run", help="I1: diagnose and patch one failing test end to end")
    p.add_argument("repo", help="repository root")
    p.add_argument("--test", required=True, help="pytest node id of the failing test")
    p.add_argument(
        "--context",
        choices=["graph", "traced", "files", "files_tb"],
        default="graph",
        help="graph: Stage C bundle (C2, ours); traced: tracer first, then C2 with the traced "
        "chain pinned; files: whole files by keyword search (C0); files_tb: traceback files "
        "first, then keyword search (C0p)",
    )
    p.add_argument(
        "--model",
        default="qwen2.5:1.5b",
        help="first (smallest) model: 'ollama:NAME', bare NAME (Ollama) or 'openai:NAME'",
    )
    p.add_argument(
        "--escalate-to",
        nargs="*",
        metavar="MODEL",
        help="larger models to try, in order, only if the previous one fails",
    )
    p.add_argument("--num-ctx", type=int, default=8192)
    p.add_argument("--budget", type=int, default=6000, help="context budget in tokens")
    p.add_argument("--depth", type=int, default=6, help="feeder depth for the graph pack")
    p.add_argument(
        "--handoff",
        choices=["none", "diagnosis"],
        default="diagnosis",
        help="diagnosis: show a failed attempt (root cause, edit, test result) to the next model",
    )
    p.add_argument("--snapshot", help="40-hex commit SHA (default: from git)")
    p.add_argument("--out", default="testing/results", help="where to write run.json")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--record", metavar="CASSETTE", help="save the model reply for replay")
    g.add_argument("--replay", metavar="CASSETTE", help="use a saved reply instead of the model")
    p.add_argument(
        "--ground-truth",
        help="ground_truth.toml to score against (default: next to the repo, if present)",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_run)


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(prog="repobridge-run")
    add_run_command(parser.add_subparsers(dest="command"))
    args = parser.parse_args()
    sys.exit(args.func(args))
