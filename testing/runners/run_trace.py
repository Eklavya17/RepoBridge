"""I3: does following the value one function at a time find the root cause? (docs/results)

Per fixture and model, from the failing test's traceback only:
- ``trace``: ``trace_origin`` (one question per function);
- ``single``: one repair call with the C2 pack, scored on the root cause it names.
Then, with no model, whether the root cause is in full source in the C2 pack, plain and with the
traced chain pinned. No patches are applied.

    python testing/runners/run_trace.py --models ollama:qwen2.5:1.5b \
        --record tests/cassettes/trace_fixtures.json
"""

import argparse
import json
import re
from pathlib import Path

from repobridge.agents.coordinator import trace_origin
from repobridge.agents.llm import LLMError, RecordingClient, make_client
from repobridge.agents.repair import propose_repair
from repobridge.context.anchors import parse_traceback
from repobridge.context.prompt import graph_context
from repobridge.evaluation import load_fixture
from repobridge.evaluation.end_to_end import names_match

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "testing" / "fixtures"


def full_functions(text: str) -> set[str]:
    return set(re.findall(r"^### (\S+)  \(.*; full\)$", text, re.MULTILINE))


def run(fx, client, fracs, values) -> dict:
    root = fx.root_cause
    failure = parse_traceback(fx.traceback, fx.root)
    observed = fx.observed() if values else None
    trace = trace_origin(fx.graph, failure, client, observed=observed)
    name = {i: fx.graph.entity(i).qualified_name for i in trace.chain}
    row = {
        "fixture": fx.name,
        "model": client.model,
        "values": values,
        "root_cause": root,
        "trace_origin": name.get(trace.origin, ""),
        "trace_correct": name.get(trace.origin) == root,
        "root_in_chain": root in name.values(),
        "trace": trace.to_dict() | {"chain": list(name.values())},
        "packs": {},
    }
    for frac in fracs:
        budget = max(1, round(fx.repo_tokens() * frac))
        plain = graph_context(fx.graph, fx.node_id, fx.traceback, budget=budget)
        pinned = graph_context(fx.graph, fx.node_id, fx.traceback, budget=budget, pinned=trace.pins)
        single = {"named": "", "correct": False}
        try:
            got = propose_repair(client, fx.node_id, failure, plain)
            single = {
                "named": got.root_cause_function,
                "correct": names_match(got.root_cause_function, root),
                "prompt_tokens": got.reply.prompt_tokens,
            }
        except LLMError as exc:
            single["error"] = str(exc)
        row["packs"][str(frac)] = {
            "plain_root_full": root in full_functions(plain.text),
            "pinned_root_full": root in full_functions(pinned.text),
            "tokens": [plain.tokens, pinned.tokens],
            "single": single,
        }
    return row


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--fixtures", nargs="*")
    ap.add_argument("--fracs", nargs="+", type=float, default=[0.4, 0.6])
    ap.add_argument("--values", action="store_true", help="use observed local values")
    ap.add_argument("--record", help="cassette to record replies in")
    ap.add_argument("--out", default=str(ROOT / "testing" / "results" / "trace"))
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for spec in args.models:
        client = make_client(spec)
        if args.record:
            client = RecordingClient(client, args.record)
        for fdir in sorted(p for p in FIXTURES.iterdir() if (p / "ground_truth.toml").exists()):
            if args.fixtures and fdir.name not in args.fixtures:
                continue
            row = run(load_fixture(fdir), client, args.fracs, args.values)
            rows.append(row)
            print(
                row["model"],
                row["fixture"],
                "origin:",
                row["trace_origin"] or "-",
                row["trace_correct"],
                row["trace"]["stopped"],
                "chain:",
                " > ".join(row["trace"]["chain"]),
                {
                    k: (v["plain_root_full"], v["pinned_root_full"], v["single"]["correct"])
                    for k, v in row["packs"].items()
                },
                flush=True,
            )
            name = re.sub(r"\W+", "_", "_".join(args.models)) + ("_values" if args.values else "")
            (out / f"{name}.json").write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
