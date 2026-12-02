# References

Each entry is grouped by role. "Repo" links were checked with `git ls-remote` on 2026-11-15. Entries marked **unverified** could not be confirmed online.

## Base system and positioning (see `architecture_v1.md`)
- **ARISE** (base system we improve on): https://arxiv.org/abs/2605.03117 · https://github.com/FARD-Lab/ARISE
- **When Sub-Agents Work in Parallel** (dynamic concurrency study): https://arxiv.org/abs/2610.10263
- **Complex Agents, Shallow Tests** (harness test adequacy, HarnessTester): https://arxiv.org/abs/2610.04921
- **AgentBug-Smith / Live-Harness-Bench**: https://arxiv.org/abs/2609.37864 · https://github.com/EaminC/AgentBug-Smith
- **ContextSniper** (layered code memory, snipped output; prior art for our L2/L3): https://arxiv.org/abs/2607.01916
- **Codetrip / Revision-Consistent Code Context** (prior art for snapshot consistency): https://arxiv.org/abs/2611.21616 · https://github.com/mengshi02/codetrip

## Context dilution and context management
- **MOSAN**: "An autonomous agentic framework for cross-campaign generalization and sensor shift adaptation." https://doi.org/10.1088/2632-2153/ae9fb7. Repo: https://github.com/Docdomee/MOSAN. We adapt its Single Ledger, Decider without chat history, graph memory and ghost nodes.
- **ACE**: Agentic Context Engineering (ICLR 2026). https://arxiv.org/abs/2510.04618. Repo: https://github.com/ace-agent/ace. We adopt its delta-entry updates to avoid context collapse.
- **Sense and Sensitivity**: semantic recall in long-context code reasoning. https://arxiv.org/abs/2505.13353
- **Long-range dependency handling in code LLMs**: https://arxiv.org/abs/2407.21049
- **Hierarchical Context Pruning**: https://arxiv.org/abs/2406.18294
- **SWE-Pruner**: https://arxiv.org/abs/2601.16746
- **Context as a Tool** (CAT): https://arxiv.org/abs/2512.22087
- **On Problems of Implicit Context Compression for SWE Agents**: https://arxiv.org/abs/2605.11051
- **Rivet**: Utility-Preserving Context Control for Repository-Level Coding Agents. https://arxiv.org/abs/2610.34967 (confirmed 2026-11-30; grounding, utility linking and budget shaping; see `build_plan.md`)
- **The Complexity Trap** (observation masking vs. LLM summarization): https://arxiv.org/abs/2508.21433

## Repository graphs and retrieval
- **ARISE**: https://arxiv.org/abs/2605.03117. Repo: https://github.com/FARD-Lab/ARISE
- **LocAgent** (ACL 2025): https://arxiv.org/abs/2503.09089. Repo: https://github.com/gersteinlab/LocAgent
- **RepoScope** (ICSE 2026): https://arxiv.org/abs/2507.14791
- **RepoLens**: https://arxiv.org/abs/2509.21427
- **CoSIL** (ASE 2025): https://arxiv.org/abs/2503.22424
- **Agentless**: https://arxiv.org/abs/2407.01489. Repo: https://github.com/OpenAutoCoder/Agentless
- **CodexGraph**, **RepoGraph**: related graph-retrieval systems, still to be read.

## Agent architecture and memory
- **MASAI**: https://arxiv.org/abs/2406.11638
- **MetaGPT**: https://arxiv.org/abs/2308.00352
- **SWE-Exp**: https://arxiv.org/abs/2507.23361
- **SWE-Debate**: https://arxiv.org/abs/2507.23348

## Debugging and vulnerabilities
- **IRIS** (ICLR 2025): https://arxiv.org/abs/2405.17238
- **RepoAudit** (ICML 2025): https://arxiv.org/abs/2501.18160. Repo: https://github.com/PurCL/RepoAudit
- **TraceCoder**: https://arxiv.org/abs/2602.06875
- **PracRepair**, **GraphLocator**, **ProtocolGuard**, **VulTriage**, **VulnGym**: see `docs/research/Debugging Architectures/`
- **SWE-agent**: https://github.com/SWE-agent/SWE-agent
- **OpenHands**: https://github.com/OpenHands/OpenHands

## Optimization
- **PerfAgent**: https://arxiv.org/abs/2607.19653
- **ACCLAIM**: https://arxiv.org/abs/2604.04238
- **SWE-Perf**: https://proceedings.mlr.press/v306/he26y.html
- **SWE-fficiency**: https://proceedings.mlr.press/v306/ma26l.html

## Concurrency
- **ConFixAgent**: https://arxiv.org/abs/2604.05753
- **Fray**: https://github.com/cmu-pasta/fray
- **Spaghetti Bench**: https://github.com/cmu-pasta/spaghetti-bench

## Communication
- **NLIP / ECMA-430**: https://github.com/nlip-project
- **nlip_sdk** 0.1.3 (message models): https://github.com/nlip-project/nlip_sdk (Apache-2.0)
- **nlip_server** 0.1.3 (FastAPI server): https://github.com/nlip-project/nlip_server (Apache-2.0)
