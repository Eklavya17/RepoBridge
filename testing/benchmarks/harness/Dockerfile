# The SWE-bench evaluation harness, run from Linux on any machine (docs/evaluation.md §6.7).
#
# Running the harness directly on Windows writes CRLF line endings into the test script it
# sends to each task container, so `conda activate` and the test patch fail and every task
# looks unresolved (seen 2026-12-02). Inside this image it runs from Linux and only talks to
# the host's Docker engine through its socket; task images are pulled by that engine.
#
#   docker build -t repobridge-swebench testing/benchmarks/harness
#   docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
#       -v <results dir>:/work -v <hf cache>:/root/.cache/huggingface \
#       repobridge-swebench --dataset_name SWE-bench/SWE-bench_Lite --predictions_path gold \
#       --instance_ids sympy__sympy-13773 --max_workers 1 --run_id check --timeout 1800

FROM python:3.11-slim

# The harness stops and removes task containers with the docker CLI (docker_utils.py); without
# it, containers are left running. Only the client binary is copied; the engine is the host's.
COPY --from=docker:27.5.1-cli /usr/local/bin/docker /usr/local/bin/docker

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Pinned: the version checked against the pilot on 2026-12-02.
RUN pip install --no-cache-dir swebench==5.0.2

WORKDIR /work
ENTRYPOINT ["python", "-m", "swebench.harness.run_evaluation"]
