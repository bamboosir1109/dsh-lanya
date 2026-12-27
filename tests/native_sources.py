"""Rebuild pinned, byte-identical test inputs from shared upstream sources.

No production patcher, active plugin or session is used to create its own
test input. The resulting modules are only written into temporary fixtures.
"""
import hashlib
import json
from pathlib import Path
import sys

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _verified(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Unexpected native test fixture bytes")
    return data


def picker_bridge():
    """Frozen 0.8.1 variant. Keep the BSD-3-Clause license in both fixtures."""
    root = FIXTURES / "meme_qq_picker"
    base = (FIXTURES / "onebot_egress/lib/bridge.js").read_bytes()
    delta = json.loads((root / "bridge.edits.json").read_text(encoding="utf-8"))
    lines = _verified(base, delta["base_sha256"]).decode("utf-8").splitlines(keepends=True)
    # Offsets always refer to the unmodified base, hence reverse order.
    for edit in reversed(delta["edits"]):
        lines[edit["start"]:edit["end"]] = edit["lines"]
    expected = json.loads((root / "provenance.json").read_text(encoding="utf-8"))["files"]["bridge.js"]
    result = "".join(lines).encode("utf-8")
    if len(result) != expected["bytes"]:
        raise ValueError("Unexpected bridge size")
    return _verified(result, expected["sha256"])


def memory_tool():
    """Extract the original 0.5.23 tool; only defineTool uses a host stub."""
    source = (FIXTURES / "memento_native_0_5_23/index.mjs").read_bytes()
    start = source.index(b"function toToolError(")
    end = source.index(b"\n}\n", source.index(b"function renderMemoryResult(", start)) + 3
    prelude = b"""// Unmodified dsh-memento 0.5.23 native tool consumer; Apache-2.0.
// Only host defineTool is an identity seam; protocol/store below are real.
import { MemoryError } from './lib/errors.mjs'
import { agentKeyOf } from './lib/workspace.mjs'
const defineTool = definition => definition
"""
    return _verified(prelude + source[start:end],
                     "85f5a84446b9319088460b4f326bf198e54bc55b3b99aefa71c0dc5d57bbca53")


if __name__ == "__main__":
    sys.stdout.buffer.write(memory_tool())
