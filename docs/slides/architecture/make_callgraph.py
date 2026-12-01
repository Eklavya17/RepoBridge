"""Draw the call graph of the test repo from the real graph store (Graphviz).

    uv run python docs/slides/architecture/make_callgraph.py
Writes callgraph.dot and callgraph.png next to this file.
"""

import subprocess
from pathlib import Path

from repobridge.core import ids
from repobridge.core.schemas import EntityKind, Relation
from repobridge.ingestion.python_ast import index_repository

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2] / "testing" / "fixtures" / "cross_file_none" / "repo"
INK, MUTED, GREY, FILE_BG, TEST = "#1F2A37", "#6B7280", "#9CA3AF", "#F3F4F6", "#6D28D9"


def main() -> None:
    result = index_repository(REPO, ids.make_snapshot("a" * 40))
    names = {e.entity_id: e for e in result.entities}
    callables = [
        e
        for e in result.entities
        if e.kind in (EntityKind.FUNCTION, EntityKind.METHOD, EntityKind.TEST)
    ]
    by_file: dict[str, list] = {}
    for e in callables:
        by_file.setdefault(e.path, []).append(e)

    def nid(entity_id: str) -> str:
        return "n_" + "".join(c if c.isalnum() else "_" for c in entity_id)

    lines = [
        'digraph G { rankdir=LR; nodesep=0.18; ranksep=0.45; bgcolor="white"; pad=0.2;',
        'node [fontname="Arial", fontsize=13, shape=box, style="rounded,filled", '
        f'fillcolor="white", color="{INK}"];',
        f'edge [color="{INK}", arrowsize=0.7];',
    ]
    for path, ents in sorted(by_file.items()):
        lines.append(
            f'subgraph "cluster_{path}" {{ label="{path}"; labeljust=l; fontname="Arial"; '
            f'fontsize=12; fontcolor="{MUTED}"; style="rounded,filled"; fillcolor="{FILE_BG}"; '
            f'color="{GREY}";'
        )
        for e in sorted(ents, key=lambda x: x.qualified_name):
            short = e.qualified_name.split(".", 1)[1].replace("test_checkout.", "")
            color = TEST if e.kind is EntityKind.TEST else INK
            lines.append(f'{nid(e.entity_id)} [label="{short}", color="{color}"];')
        lines.append("}")
    for g in result.edges:
        if g.relation is not Relation.CALLS or g.src not in names:
            continue
        if names[g.src].kind not in (EntityKind.FUNCTION, EntityKind.METHOD, EntityKind.TEST):
            continue
        if not g.resolved:
            label = g.dst.removeprefix(ids.UNRESOLVED_PREFIX)
            u = nid(g.src) + "_u_" + "".join(c if c.isalnum() else "_" for c in label)
            lines.append(
                f'{u} [shape=plaintext, style="", fontsize=11, fontcolor="{MUTED}", '
                f'label="? {label}"]; {nid(g.src)} -> {u} [style=dashed, color="{GREY}"];'
            )
        elif names[g.dst].kind is EntityKind.CLASS:
            continue  # constructor calls to classes without __init__ are omitted for clarity
        else:
            lines.append(f"{nid(g.src)} -> {nid(g.dst)};")
    lines.append("}")
    dot = HERE / "callgraph.dot"
    dot.write_text("\n".join(lines), encoding="utf-8")
    subprocess.run(
        ["dot", "-Tpng", "-Gdpi=220", "-o", str(HERE / "callgraph.png"), str(dot)], check=True
    )
    print("wrote", HERE / "callgraph.png")


if __name__ == "__main__":
    main()
