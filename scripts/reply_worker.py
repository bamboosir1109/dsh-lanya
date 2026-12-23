"""Bounded request frames on the parent process's private pipes. No listener."""
import json
import re
import sys


def _frame(handler, line):
    request_id, separator, raw = line.partition(b" ")
    if not separator or not re.fullmatch(b"[0-9a-f]{32}", request_id):
        raise ValueError("Invalid request id")
    try:
        value = handler(raw)
        result = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
        if len(result) > 2 * 1024 * 1024:
            raise ValueError("Response too large")
    except Exception:
        # Never echo a request, local exception text, or an earlier response.
        result = b"null"
    return request_id + b" " + result + b"\n"


def serve(handler, limit):
    # One outstanding request per child. The caller selects a fixed entry
    # point at process creation, never a module or function from the frame.
    while True:
        line = sys.stdin.buffer.readline(32 + 1 + limit + 2)
        if not line:
            return 0
        if len(line) > 32 + 1 + limit + 1 or not line.endswith(b"\n"):
            return 1
        response = _frame(handler, line[:-1])
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
        del line, response
