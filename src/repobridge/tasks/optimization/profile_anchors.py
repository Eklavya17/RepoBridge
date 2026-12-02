"""Profile anchors for optimization (first half of work package O3).

Run a benchmark under cProfile, keep the frames that belong to the repository, and map each one to
its graph entity with `entity_at` (core request R1). The hottest entities by self time become the
anchors where retrieval starts, the way a stack trace does for debugging.

The benchmark runs in a separate Python process with the repository as its working directory, so
its modules never mix with ours. Costs are returned, not stored: putting them on the graph as
observed attributes is the profile overlay (rest of O3), which needs `add_overlay` (core R2).
"""

import os
import pstats
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from repobridge.context.anchors import entity_at
from repobridge.graph.traversal import Graph


@dataclass(frozen=True)
class Hotspot:
    entity: str  # qualified name
    self_time: float  # seconds spent in the function itself
    cum_time: float  # seconds including callees
    calls: int
    share: float  # self_time / total self time of repository frames


def profile_benchmark(repo: Path, module: str, timeout: float = 120.0) -> pstats.Stats:
    """Run ``python -m <module>`` under cProfile in ``repo`` and return its stats."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "bench.prof"
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(repo)}
        subprocess.run(
            [sys.executable, "-m", "cProfile", "-o", str(out), "-m", module],
            cwd=repo,
            env=env,
            check=True,
            capture_output=True,
            timeout=timeout,
        )
        return pstats.Stats(str(out))


def hotspots(graph: Graph, repo: Path, stats: pstats.Stats) -> list[Hotspot]:
    """Repository frames mapped to entities, hottest (by self time) first."""
    repo = repo.resolve()
    totals: dict[str, list[float]] = {}
    for (filename, line, _func), (_cc, ncalls, tottime, cumtime, _callers) in stats.stats.items():
        try:
            rel = Path(filename).resolve().relative_to(repo).as_posix()
        except ValueError:
            continue  # standard library, site-packages, <string>, built-ins
        entity = entity_at(graph, rel, line)
        if entity is None:
            continue  # module-level code, generated __init__, etc.
        t = totals.setdefault(entity.qualified_name, [0.0, 0.0, 0])
        t[0] += tottime
        t[1] = max(t[1], cumtime)
        t[2] += ncalls
    whole = sum(t[0] for t in totals.values()) or 1.0
    spots = [Hotspot(name, t[0], t[1], int(t[2]), t[0] / whole) for name, t in totals.items()]
    return sorted(spots, key=lambda h: (-h.self_time, h.entity))


def profile_anchors(
    graph: Graph,
    repo: Path,
    module: str,
    entry: str | None = None,
    min_share: float = 0.05,
    top: int = 3,
) -> tuple[list[str], list[Hotspot]]:
    """Anchors = the benchmark entry (if given) plus up to ``top`` hotspots with at least
    ``min_share`` of the repository's self time. Returns (anchor names, all hotspots)."""
    spots = hotspots(graph, repo, profile_benchmark(repo, module))
    hot = [h.entity for h in spots if h.share >= min_share][:top] or [spots[0].entity]
    anchors = ([entry] if entry else []) + [h for h in hot if h != entry]
    return anchors, spots
