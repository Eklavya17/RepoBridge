# Run walkthrough deck

`repobridge_run_walkthrough.pptx` (14 slides): pipeline, the real call graph of
`testing/fixtures/cross_file_none`, graph records, a context pack, question → finding → gate,
an NLIP message, the message sequence, snapshot invalidation, and the optimization and
concurrency overlays. Each slide says whether it shows real output or a designed step.

Rebuild:

```bash
uv run python docs/slides/run_walkthrough/make_figures.py   # needs Graphviz `dot`/`neato`
node docs/slides/run_walkthrough/deck.js <pptx-skill>/scripts/apply_theme.js   # needs pptxgenjs
```

`figs/*.dot` are the Graphviz sources; edit those or `make_figures.py` to change a diagram.
