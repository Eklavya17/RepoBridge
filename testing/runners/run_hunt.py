"""Mode B on the fixtures (I3): find each planted bug with its tests hidden.

    python testing/runners/run_hunt.py --model ollama:gemma4:e4b \
        --record tests/cassettes/hunt_fixtures.json

Scored per fixture against ``ground_truth.toml``:
- ``hit_rank``: rank of the first suspect whose sink is the crash site;
- ``seed_is_root``: that suspect's seed is the ground-truth root cause;
- ``confirmed``: a generated test made it fail there;
- ``other_confirmed``: confirmed suspects elsewhere (each needs reading: a false alarm or a real
  second bug).
"""

import argparse
import json
import tomllib
from pathlib import Path

from repobridge.agents.llm import RecordingClient, ReplayClient, make_client
from repobridge.evaluation.end_to_end import names_match
from repobridge.pipeline.hunt import hunt

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "testing" / "fixtures"


def score(result: dict, gt: dict) -> dict:
    crash = gt["task"].get("crash_site", "")
    root = gt["root_cause"]["entity"]
    hits = [s for s in result["suspects"] if names_match(s["sink"], crash)]
    first = hits[0] if hits else None
    return {
        "seeds": len(result["seeds"]),
        "suspects": len(result["suspects"]),
        "hit_rank": first["rank"] if first else None,
        "seed_is_root": bool(first and names_match(first["seed"], root)),
        "confirmed": bool(first and first["confirmed"]),
        "other_confirmed": [
            f"{s['seed']} -> {s['sink']}" for s in result["confirmed"] if s is not first
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default="ollama:gemma4:e4b")
    ap.add_argument("--fixtures", nargs="*")
    ap.add_argument("--top-k", type=int, default=3)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--record")
    g.add_argument("--replay")
    ap.add_argument("--no-model", action="store_true", help="suspects only, no confirmation")
    ap.add_argument("--out", default=str(ROOT / "testing" / "results" / "hunt"))
    args = ap.parse_args()

    client = None
    if not args.no_model:
        model = args.model.split(":", 1)[1] if args.model.startswith("ollama:") else args.model
        if args.replay:
            client = ReplayClient(args.replay, model=model)
        else:
            client = make_client(args.model)
            if args.record:
                client = RecordingClient(client, args.record)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for gt_path in sorted(FIXTURES.glob("*/ground_truth.toml")):
        name = gt_path.parent.name
        if args.fixtures and name not in args.fixtures:
            continue
        gt = tomllib.loads(gt_path.read_text(encoding="utf-8"))
        result = hunt(gt_path.parent / "repo", client, top_k=args.top_k)
        row = {"fixture": name, **score(result, gt), "llm": result["llm"], "result": result}
        rows.append(row)
        print(
            name,
            {k: row[k] for k in ("seeds", "suspects", "hit_rank", "seed_is_root", "confirmed")},
            "other:",
            row["other_confirmed"],
            "calls:",
            result["llm"]["calls"],
            flush=True,
        )
        suffix = "no_model" if client is None else "model"
        (out / f"hunt_{suffix}.json").write_text(
            json.dumps(rows, indent=1) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
