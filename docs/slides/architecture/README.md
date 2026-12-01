# Architecture deck (2 slides)

`repobridge_architecture.pptx`
1. How a run works: the six steps, the shared store, and what we add on top of ARISE.
2. How a repository is broken down: the test repo, the ingestion steps, real recorded rows,
   and the call graph.

Rebuild: `uv run python docs/slides/architecture/make_callgraph.py`, then
`node docs/slides/architecture/deck.js <pptx-skill>/scripts/apply_theme.js` (needs pptxgenjs).
