"""pytest plugin: save the local values of each in-repo frame when a test fails.

Copied next to the sandbox and loaded with ``-p`` (``Sandbox.run_with_values``), so it must not
import anything outside the standard library and pytest. Values are short ``repr`` strings.
"""

import json
import os
import re
from pathlib import Path

MAX_VALUES, MAX_CHARS = 20, 120


def _text(value):
    try:
        text = repr(value)
    except Exception as exc:  # a broken __repr__ must not break the run
        return f"<repr failed: {type(exc).__name__}>"
    text = re.sub(r" at 0x[0-9A-Fa-f]+", "", text)  # addresses change on every run
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "..."


def pytest_exception_interact(node, call, report):
    root = Path(os.environ["REPOBRIDGE_VALUES_ROOT"]).resolve()
    frames = []
    tb = call.excinfo.tb
    while tb is not None:
        code = tb.tb_frame.f_code
        try:
            path = Path(code.co_filename).resolve().relative_to(root).as_posix()
        except ValueError:
            path = None
        if path is not None:
            names = [n for n in tb.tb_frame.f_locals if n.isidentifier() and not n.startswith("@")]
            frames.append(
                {
                    "path": path,
                    "line": tb.tb_lineno,
                    "function": code.co_name,
                    "values": {n: _text(tb.tb_frame.f_locals[n]) for n in names[:MAX_VALUES]},
                }
            )
        tb = tb.tb_next
    out = Path(os.environ["REPOBRIDGE_VALUES_OUT"])
    if not out.exists():  # the first failure only
        out.write_text(json.dumps(frames), encoding="utf-8")
