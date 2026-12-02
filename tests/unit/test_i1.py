"""Iteration I1: anchors, packs, sandbox patching, model clients, and the end-to-end slice."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from repobridge import cli
from repobridge.agents.llm import (
    LLMError,
    LLMReply,
    OllamaClient,
    OpenAIClient,
    RecordingClient,
    ReplayClient,
    make_client,
)
from repobridge.context.anchors import parse_traceback, resolve_anchors
from repobridge.context.prompt import files_context, graph_context
from repobridge.core import ids
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository
from repobridge.pipeline.thin_slice import resolve_edit_paths, run_thin_slice
from repobridge.verification.runners import Edit, EditError, Sandbox

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT / "testing" / "fixtures" / "cross_file_none" / "repo"
TEST = "tests/test_checkout.py::test_checkout_without_discount"
SNAP = ids.make_snapshot("a" * 40)
CASSETTE = ROOT / "tests" / "cassettes" / "i1_cross_file_none.json"


@pytest.fixture(scope="module")
def graph():
    store = GraphStore()
    store.save(index_repository(REPO, SNAP))
    return Graph(store)


@pytest.fixture(scope="module")
def failure():
    with Sandbox(REPO) as box:
        result = box.run_tests(TEST)
        assert not result.passed
        return parse_traceback(result.output, box.root)


class FakeClient:
    """Returns a fixed JSON reply; counts calls."""

    def __init__(self, reply: dict, model: str = "fake") -> None:
        self.reply, self.model, self.calls = json.dumps(reply), model, 0

    def complete(self, system, user, schema=None):
        self.calls += 1
        self.last_user = user
        return LLMReply(self.reply, self.model, 100, 20, 0.1)


GOOD = {
    "root_cause": {"function": "shop.discount.lookup_rate", "explanation": "missing default"},
    "edits": [
        {
            "path": "shop/discount.py",
            "search": 'return settings.get("discount")',
            "replace": 'return settings.get("discount", 0)',
        }
    ],
}
BREAKS_OTHERS = {
    "root_cause": {"function": "shop.pricing.apply_rate", "explanation": "x"},
    "edits": [
        {
            "path": "shop/pricing.py",
            "search": "return round(amount * (1 - rate), 2)",
            "replace": "return round(amount * (1 - 0.05), 2)",
        }
    ],
}


# ----------------------------------------------------------------- anchors and packs


@pytest.fixture(scope="module")
def traceback_text():
    with Sandbox(REPO) as box:
        return box.run_tests(TEST).output


def test_traceback_parsing_keeps_error_and_repo_frames(failure):
    assert failure.error_type == "TypeError" and "NoneType" in failure.message
    assert [f.path for f in failure.frames] == [
        "tests/test_checkout.py",
        "shop/checkout.py",
        "shop/pricing.py",
        "shop/pricing.py",
    ]
    assert failure.frames[-1].function == "apply_rate"


def test_real_traceback_anchors_skip_library_frames(graph, traceback_text):
    a = resolve_anchors(graph, names=[TEST], traceback=traceback_text)
    assert [e.qualified_name for e in a.entities][-1] == "shop.pricing.apply_rate"
    assert a.unresolved == []  # pytest/pluggy frames are not reported as unresolved anchors


def test_graph_context_from_real_traceback_reaches_root_cause(graph, traceback_text):
    """Regression: with every stack frame as an anchor, expansion used to stop at the anchors."""
    ctx = graph_context(graph, TEST, traceback_text)
    assert "shop.discount.lookup_rate" in ctx.items
    assert "shop.discount.resolve_rate" in ctx.items
    assert not any("legacy" in n for n in ctx.items)
    assert "(shop/discount.py lines 18-19; full)" in ctx.text  # paths shown for patching


def test_graph_context_respects_budget(graph, traceback_text):
    ctx = graph_context(graph, TEST, traceback_text, budget=80)
    assert ctx.tokens <= 80 and ctx.excluded > 0


def test_files_context_is_whole_files_by_keyword_rank(failure):
    ctx = files_context(REPO, failure, TEST, budget=6000)
    assert ctx.kind == "files" and ctx.items[0] == "tests/test_checkout.py"
    assert all(i.endswith(".py") for i in ctx.items)


# ----------------------------------------------------------------- sandbox patching


def test_edits_apply_only_when_search_is_unique():
    with Sandbox(REPO) as box:
        diff = box.apply_edits([Edit(**GOOD["edits"][0])])
        assert '+    return settings.get("discount", 0)' in diff
        with pytest.raises(EditError, match="found 0 times"):
            box.apply_edits([Edit("shop/discount.py", "no such text", "x")])
        with pytest.raises(EditError, match=r"found [2-9] times"):
            box.apply_edits([Edit("shop/discount.py", "return", "x")])
        with pytest.raises(EditError, match="not a file in the repo"):
            box.apply_edits([Edit("../outside.py", "a", "b")])
    assert 'settings.get("discount")' in (REPO / "shop" / "discount.py").read_text()


def test_edit_paths_resolved_through_graph(graph):
    edits, notes = resolve_edit_paths(graph, REPO, [Edit("shop/discount.lookup_rate", "a", "b")])
    assert edits[0].path == "shop/discount.py" and "via shop.discount.lookup_rate" in notes[0]


# ----------------------------------------------------------------- the slice


def test_slice_resolves_with_a_correct_patch(tmp_path):
    rec = run_thin_slice(REPO, TEST, FakeClient(GOOD), snapshot=SNAP, out_dir=tmp_path)
    assert rec["resolved"] and rec["status"] == "resolved"
    assert rec["root_cause_predicted"] == "shop.discount.lookup_rate"
    assert rec["attempts"][0]["regressions"] == []
    saved = json.loads((Path(rec["out_dir"]) / "run.json").read_text())
    assert saved["schema"] == "repobridge.run/v1" and saved["resolved"]
    assert (Path(rec["out_dir"]) / "attempt1-patch.diff").exists()


def test_regressions_mean_not_resolved_and_ladder_escalates():
    small, big = FakeClient(BREAKS_OTHERS, "small"), FakeClient(GOOD, "big")
    rec = run_thin_slice(REPO, TEST, [small, big], snapshot=SNAP)
    first, second = rec["attempts"]
    assert first["status"] == "not_resolved" and first["target_passed"] and first["regressions"]
    assert second["status"] == "resolved" and rec["model_used"] == "big"


def test_ladder_stops_at_first_success():
    small, big = FakeClient(GOOD, "small"), FakeClient(GOOD, "big")
    rec = run_thin_slice(REPO, TEST, [small, big], snapshot=SNAP)
    assert rec["model_used"] == "small" and big.calls == 0


def test_no_op_edits_are_rejected():
    noop = {
        "root_cause": {"function": "x", "explanation": "x"},
        "edits": [{"path": "shop/pricing.py", "search": "a", "replace": "a"}],
    }
    rec = run_thin_slice(REPO, TEST, FakeClient(noop), snapshot=SNAP)
    assert rec["status"] == "no_patch" and "change nothing" in rec["error"]


def test_prompt_puts_code_before_task(graph, failure):
    client = FakeClient(GOOD)
    run_thin_slice(REPO, TEST, client, snapshot=SNAP)
    assert client.last_user.index("## Code selected") < client.last_user.index("## Task")
    assert "shop.discount.lookup_rate" in client.last_user


# ----------------------------------------------------------------- recorded real runs


@pytest.mark.parametrize(
    "context,root_cause,patched",
    [
        ("graph", "lookup_rate", "shop/discount.py"),
        ("files", "apply_rate", "shop/pricing.py"),
    ],
)
def test_recorded_runs_replay_exactly(context, root_cause, patched):
    clients = [
        ReplayClient(CASSETTE, model="qwen2.5:1.5b"),
        ReplayClient(CASSETTE, model="gemma4:e4b"),
    ]
    rec = run_thin_slice(REPO, TEST, clients, context=context, snapshot=SNAP, handoff="none")
    assert rec["resolved"] and rec["model_used"] == "gemma4:e4b"
    assert rec["attempts"][0]["status"] != "resolved"  # the 1.5B model failed in both runs
    assert root_cause in rec["root_cause_predicted"] and rec["patch_files"] == [patched]


def test_replay_fails_loudly_on_unknown_request():
    with pytest.raises(LLMError, match="no recorded reply"):
        ReplayClient(CASSETTE, model="gemma4:e4b").complete("sys", "never asked")


def test_recording_clients_share_one_file(tmp_path):
    path = tmp_path / "c.json"
    a, b = (
        RecordingClient(FakeClient(GOOD, "a"), path),
        RecordingClient(FakeClient(GOOD, "b"), path),
    )
    a.complete("s", "u")
    b.complete("s", "u")
    assert len(json.loads(path.read_text())) == 2


def test_cli_run_with_replay(tmp_path, capsys):
    code = cli.main(
        [
            "run",
            str(REPO),
            "--test",
            TEST,
            "--model",
            "qwen2.5:1.5b",
            "--escalate-to",
            "gemma4:e4b",
            "--snapshot",
            "a" * 40,
            "--replay",
            str(CASSETTE),
            "--handoff",
            "none",  # recorded before handoff existed
            "--out",
            str(tmp_path),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0 and "status:     resolved" in out and "attempt 2:  gemma4:e4b: resolved" in out


# ----------------------------------------------------------------- model clients


def test_make_client_specs():
    assert isinstance(make_client("gemma4:e4b"), OllamaClient)
    assert make_client("ollama:qwen2.5:1.5b").model == "qwen2.5:1.5b"
    c = make_client("openai:gpt-test")
    assert isinstance(c, OpenAIClient) and c.model == "gpt-test"


class _FakeOpenAI(BaseHTTPRequestHandler):
    seen: list = []
    reject_temperature = False

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).seen.append((self.path, self.headers.get("authorization"), body))
        if type(self).reject_temperature and "temperature" in body:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error": "Unsupported value: temperature"}')
            return
        reply = {
            "choices": [{"message": {"content": json.dumps(GOOD)}}],
            "usage": {"prompt_tokens": 42, "completion_tokens": 7},
        }
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(reply).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_openai():
    _FakeOpenAI.seen, _FakeOpenAI.reject_temperature = [], False
    server = HTTPServer(("127.0.0.1", 0), _FakeOpenAI)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_openai_client_request_and_usage(fake_openai):
    client = OpenAIClient("gpt-test", base_url=fake_openai, api_key="test-key")
    reply = client.complete("sys", "user JSON please")
    path, auth, body = _FakeOpenAI.seen[0]
    assert path == "/v1/chat/completions" and auth == "Bearer test-key"
    assert body["model"] == "gpt-test" and body["response_format"] == {"type": "json_object"}
    assert body["temperature"] == 0.0
    assert json.loads(reply.text) == GOOD and (reply.prompt_tokens, reply.completion_tokens) == (
        42,
        7,
    )


def test_openai_client_retries_without_temperature(fake_openai):
    _FakeOpenAI.reject_temperature = True
    reply = OpenAIClient("gpt-test", base_url=fake_openai, api_key="k").complete("s", "u")
    assert len(_FakeOpenAI.seen) == 2 and "temperature" not in _FakeOpenAI.seen[1][2]
    assert json.loads(reply.text) == GOOD


def test_openai_client_needs_a_key_for_openai_com(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        OpenAIClient("gpt-test", base_url="https://api.openai.com/v1").complete("s", "u")


# ------------------------------------------------------------ handoff between ladder steps

RIGHT_PLACE_BAD_EDIT = {
    "root_cause": {"function": "shop.discount.lookup_rate", "explanation": "returns None"},
    "edits": [
        {
            "path": "shop/discount.py",
            "search": 'return settings.get("discount")',
            "replace": 'return settings.get("discount", None)',
        }
    ],
}


def test_handoff_none_keeps_the_prompt_unchanged():
    small, large = FakeClient(RIGHT_PLACE_BAD_EDIT, "small"), FakeClient(GOOD, "large")
    rec = run_thin_slice(REPO, TEST, [small, large], snapshot=SNAP, handoff="none")
    assert rec["resolved"] and small.calls == large.calls == 1
    assert "Earlier attempts" not in large.last_user
    assert large.last_user == small.last_user
    assert "given_prior" not in rec["attempts"][1]


def test_handoff_diagnosis_shows_the_failed_attempt():
    small, large = FakeClient(RIGHT_PLACE_BAD_EDIT, "small"), FakeClient(GOOD, "large")
    rec = run_thin_slice(REPO, TEST, [small, large], snapshot=SNAP, handoff="diagnosis")
    assert rec["handoff"] == "diagnosis" and rec["resolved"]
    assert "Earlier attempts" not in small.last_user
    prompt = large.last_user
    assert "Another model (small) said the root cause is `shop.discount.lookup_rate`" in prompt
    assert 'settings.get("discount", None)' in prompt  # the edit it tried
    assert "the failing test still fails" in prompt  # what happened
    assert "may be wrong" in prompt
    second = rec["attempts"][1]
    assert second["given_prior"] == ["shop.discount.lookup_rate"]
    assert second["followed_prior"] is True


def test_planted_wrong_prior_is_recorded_and_can_mislead():
    """A wrong earlier diagnosis reaches the model; if the model repeats it, the run records
    followed_prior so its effect can be counted."""
    from repobridge.agents.repair import PriorAttempt

    wrong = PriorAttempt("earlier", "shop.pricing.apply_rate", "rate is None here", (), "failed")
    follows = FakeClient(BREAKS_OTHERS, "large")
    rec = run_thin_slice(REPO, TEST, [follows], snapshot=SNAP, planted_prior=wrong)
    assert rec["planted_prior"] == "shop.pricing.apply_rate"
    assert "said the root cause is `shop.pricing.apply_rate`" in follows.last_user
    assert rec["attempts"][0]["followed_prior"] is True
    ignores = FakeClient(GOOD, "large")
    rec = run_thin_slice(REPO, TEST, [ignores], snapshot=SNAP, planted_prior=wrong)
    assert rec["resolved"] and rec["attempts"][0]["followed_prior"] is False


def test_unknown_handoff_is_rejected():
    with pytest.raises(ValueError, match="handoff"):
        run_thin_slice(REPO, TEST, [FakeClient(GOOD)], snapshot=SNAP, handoff="all")


def test_ollama_hard_timeout_when_server_hangs():
    """The server accepts the request and never answers: the call fails with LLMError after
    the wall-clock limit instead of blocking the run."""
    release = threading.Event()

    class Hang(BaseHTTPRequestHandler):
        def do_POST(self):
            release.wait(10)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Hang)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = OllamaClient("m", host=f"http://127.0.0.1:{server.server_port}", timeout=0.5)
        with pytest.raises(LLMError):
            client.complete("s", "u")
    finally:
        release.set()
        server.shutdown()
