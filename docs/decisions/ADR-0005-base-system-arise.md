# ADR-0005: Improve on ARISE; freeze architecture v1 before ablations

**Status:** proposed (2026-12-01). It becomes accepted when the team signs off on [`architecture_v1.md`](../architecture_v1.md).

**Context.** The ablation study needs a fixed architecture and one concrete prior system to improve on. Otherwise gains can't be attributed and the baseline is open to dispute.

**Decision.**
1. **Base system: ARISE** (arXiv 2605.03117, MIT code). It is a recent Python repository graph with def-use slicing and budgeted bundles for SWE-agent, reporting 17.3% → 22.0% on SWE-bench Lite. Its documented failures (slices stop at calls; 42% wrong-file localization; higher token use; unverified single trajectory) map onto our contributions N1–N3.
2. **The ablation is defined relative to ARISE.** B0 (SWE-agent) → B1 (+ARISE) → R1–R5, each adding one RepoBridge layer, under the same model, budget, turn cap and instances (`architecture_v1.md` §4).
3. **We do not claim as new** budgeted packs, observation masking or ledgers (ContextSniper, Complexity Trap, Rivet), or revision-consistent graphs (Codetrip). They are adopted components and cited.
4. The pipeline decisions themselves (sub-agent policy, context packs, exploration, state, NLIP) are in `architecture_v1.md` §2–§6. arXiv 2610.10263, 2610.04921 and 2609.37864 are background references only.

**Consequences.**
- Components in `architecture_v1.md` §3.1 are frozen. Changing one needs a new ADR.
- B0 and B1 must be re-run by us on our subset and model, not quoted.
- The concurrency and optimization areas keep their own baselines and report reuse of the core.
