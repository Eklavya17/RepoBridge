"""I1 single-call repair: one LLM call that names the root cause and proposes search/replace
edits, given the failure and a context pack. Later iterations split this into narrow
questions (I3) and separate agents with a gate (I4)."""

import json
from dataclasses import dataclass
from typing import Any

from repobridge.agents.llm import LLMClient, LLMReply
from repobridge.context.anchors import Failure
from repobridge.context.prompt import PromptContext
from repobridge.verification.runners import Edit

SYSTEM = (
    "You fix bugs in Python repositories. You get a failing test's error and a selection of "
    "code from the repository. Find the root cause: the place where the bad value or behaviour "
    "is created, which may be several calls away from where the error is raised. Then propose "
    "the smallest fix at the root cause. Use only the code shown. Reply with JSON only."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "root_cause": {
            "type": "object",
            "properties": {"function": {"type": "string"}, "explanation": {"type": "string"}},
            "required": ["function", "explanation"],
        },
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "search": {"type": "string"},
                    "replace": {"type": "string"},
                },
                "required": ["path", "search", "replace"],
            },
        },
    },
    "required": ["root_cause", "edits"],
}


@dataclass(frozen=True)
class RepairProposal:
    root_cause_function: str
    explanation: str
    edits: tuple[Edit, ...]
    reply: LLMReply
    parse_error: str | None = None


def build_prompt(test: str, failure: Failure, pack: PromptContext) -> str:
    stack = (
        "\n".join(f"- {f.path}:{f.line} in {f.function}: {f.code}" for f in failure.frames)
        or "- (no frames inside the repository)"
    )
    return (
        f"## Failing test\n{test}\n\n"
        f"## Error\n{failure.summary}\n\n"
        f"## Stack (outermost first)\n{stack}\n\n"
        f"## Code selected for this failure ({len(pack.items)} items, "
        f"about {pack.tokens} tokens)\n{pack.text}\n"
        "## Task\n"
        "Return JSON with:\n"
        "- root_cause.function: the fully qualified name of the function where the bug "
        "originates, as written in the headings above\n"
        "- root_cause.explanation: one or two sentences\n"
        "- edits: a list of {path, search, replace}. `path` is the file path shown in the "
        "headings. `search` must be copied exactly from that file, including indentation, and "
        "occur once. `replace` is the new text. Keep the fix minimal.\n"
    )


def parse_reply(reply: LLMReply) -> RepairProposal:
    try:
        data = json.loads(reply.text)
        rc = data.get("root_cause") or {}
        edits = tuple(
            Edit(
                path=str(e["path"]).replace("\\", "/"),
                search=str(e["search"]),
                replace=str(e["replace"]),
            )
            for e in data.get("edits") or []
        )
        return RepairProposal(
            str(rc.get("function", "")), str(rc.get("explanation", "")), edits, reply
        )
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as exc:
        return RepairProposal("", "", (), reply, parse_error=f"{type(exc).__name__}: {exc}")


def propose_repair(
    client: LLMClient, test: str, failure: Failure, pack: PromptContext
) -> RepairProposal:
    return parse_reply(client.complete(SYSTEM, build_prompt(test, failure, pack), SCHEMA))
