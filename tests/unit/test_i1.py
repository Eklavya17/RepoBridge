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
from repobridge.context.anchors import anchors_from_failure, parse_traceback
from repobridge.context.simple_pack import files_pack, graph_pack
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


def test_entity_at_maps_lines_to_innermost_entity(graph):
    assert graph.entity_at("shop/pricing.py", 11).qualified_name == "shop.pricing.apply_rate"
    assert graph.entity_at("shop/pricing.py", 26).qualified_name == "shop.pricing.PriceEngine.quote"
    assert graph.entity_at("shop/pricing.py", 1).qualified_name == "shop.pricing"
    assert graph.entity_at("not/indexed.py", 3) is None


def test_traceback_becomes_anchors(graph, failure):
    assert failure.error_type == "TypeError"
    assert [f.path for f in failure.frames] == [
        "tests/test_checkout.py",
        "shop/checkout.py",
        "shop/pricing.py",
        "shop/pricing.py",
    ]
    names = [a.entity.qualified_name for a in anchors_from_failure(graph, failure)]
    assert names[-1] == "shop.pricing.apply_rate"  # crash site last
    assert names[0] == "tests.test_checkout.test_checkout_without_discount"


def test_graph_pack_reaches_root_cause_and_skips_decoy(graph, failure):
    pack = graph_pack(graph, anchors_from_failure(graph, failure))
    assert pack.entity_names[0] == "shop.pricing.apply_rate"
    assert "shop.discount.lookup_rate" in pack.entity_names
    assert not any("legacy" in n for n in pack.entity_names)
    assert pack.tokens <= pack.bundle.token_budget


def test_pack_respects_budget(graph, failure):
    pack = graph_pack(graph, anchors_from_failure(graph, failure), budget=60)
    assert pack.tokens <= 60 and pack.bundle.excluded


def test_files_pack_is_whole_stack_files(graph, failure):
    pack = files_pack(graph, anchors_from_failure(graph, failure))
    assert pack.entity_names == ("shop.pricing", "shop.checkout", "tests.test_checkout")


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
        ("files", "shop.pricing.total_price", "shop/pricing.py"),
    ],
)
def test_recorded_runs_replay_exactly(context, root_cause, patched):
    clients = [
        ReplayClient(CASSETTE, model="qwen2.5:1.5b"),
        ReplayClient(CASSETTE, model="gemma4:e4b"),
    ]
    rec = run_thin_slice(REPO, TEST, clients, context=context, snapshot=SNAP)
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
