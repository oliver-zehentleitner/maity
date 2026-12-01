"""tools/shell_budget.py on small stand-in dashboards: what it counts as loaded by the shell,
that it fails once the bytes or the gzipped bytes are over their ceiling or the files differ
from their count, that growth under the ceiling passes, and what it prints.
Python standard library only: python3 web/tools/test_shell_budget.py
"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "shell_budget", Path(__file__).with_name("shell_budget.py")
)
shell_budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shell_budget)

failures = 0


def expect(ok, what):
    global failures
    if not ok:
        failures += 1
    print(("ok   " if ok else "FAIL ") + what)


SHELL = """<!doctype html><html><head>
<link rel="stylesheet" href="css/app.css">
<link rel="icon" href="brand/favicon.svg">
<script src="js/a.js"></script>
<script src="js/b.js?v=0123456789abcdef" defer></script>
<script>inline();</script>
</head><body></body></html>"""


def dashboard(root, files, budget, shell=SHELL):
    for name, text in {"index.html": shell, **files}.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    os.makedirs(os.path.join(root, "tools"), exist_ok=True)
    with open(os.path.join(root, "tools", "shell-budget.json"), "w", encoding="utf-8") as f:
        json.dump(budget, f)
    return shell_budget.check(root, os.path.join(root, "tools", "shell-budget.json"))


FILES = {
    "css/app.css": '@import url("parts/b.css");\nbody{}\n',
    "css/parts/b.css": "p{}\n",
    "js/a.js": "a();\n",
    "js/b.js": "b();\n",
    "brand/favicon.svg": "<svg/>",
}
size = sum(len(text.encode()) for name, text in FILES.items() if not name.endswith(".svg"))

with tempfile.TemporaryDirectory() as root:
    problems, measured, _ = dashboard(root, FILES, {"files": 4, "bytes": size, "gzip_bytes": 10**6})
    expect(problems == [], "within the budget: no problem " + repr(problems))
    expect(measured["files"] == 4, "the stylesheet, its @import and both scripts; no icon, no inline script " + repr(measured))
    expect(measured["bytes"] == size, "bytes as stored, a ?v= query dropped " + repr(measured))

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": 3, "bytes": size, "gzip_bytes": 10**6})
    expect(any(p.startswith("files: the shell loads 4 files") and "says 3" in p for p in problems), "one file over the count fails " + repr(problems))

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": 4, "bytes": size - 1, "gzip_bytes": 10**6})
    expect(any(p.startswith("bytes:") for p in problems), "one byte over the ceiling fails " + repr(problems))

with tempfile.TemporaryDirectory() as root:
    problems, measured, _ = dashboard(root, FILES, {"files": 4, "bytes": size, "gzip_bytes": 1})
    expect(any(p.startswith("gzip_bytes:") for p in problems), "over the gzipped ceiling fails " + repr(problems))

# Two pull requests that each add some bytes merge one after the other; the budget file stays
# as it is, because the ceiling has headroom.
with tempfile.TemporaryDirectory() as root:
    ceiling = {"files": 4, "bytes": size + 100, "gzip_bytes": 10**6}
    first = dict(FILES, **{"js/a.js": "a();\n" + "/* first */\n"})
    problems, measured, _ = dashboard(root, first, ceiling)
    expect(problems == [] and measured["bytes"] > size, "the first pull request grows the shell and passes " + repr(problems))
    both = dict(first, **{"js/b.js": "b();\n" + "/* second */\n"})
    problems, measured, budget = dashboard(root, both, ceiling)
    expect(problems == [] and budget == ceiling, "the second one on top of it passes too, the ceiling unchanged " + repr(problems))

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": 4, "bytes": size - 7, "gzip_bytes": 10**6})
    message = next((p for p in problems if p.startswith("bytes:")), "")
    expect(
        f"bytes: {size} is over the ceiling of {size - 7} by 7" in message
        and os.path.join(os.path.basename(root), "tools", "shell-budget.json") in message
        and "commit of its own" in message
        and "says why" in message,
        "over the ceiling, the failure says the size, the ceiling, the file and the own commit with its reason " + repr(message),
    )

expect(
    shell_budget.report("bytes", 900, 1000) == "shell bytes: 900 of a ceiling of 1000, 100 (10.0 % of the ceiling) left",
    "every run prints the size, the ceiling and what is left " + repr(shell_budget.report("bytes", 900, 1000)),
)
expect(
    shell_budget.report("gzip_bytes", 1050, 1000) == "shell gzip_bytes: 1050 of a ceiling of 1000, 50 (5.0 % of the ceiling) over",
    "and how far over it is " + repr(shell_budget.report("gzip_bytes", 1050, 1000)),
)
expect(
    shell_budget.report("files", 4, 4) == "shell files: 4 of 4 (held exactly)",
    "the file count is held exactly " + repr(shell_budget.report("files", 4, 4)),
)
expect(
    shell_budget.report("bytes", 900, "3 MB") == "shell bytes: 900 (no valid ceiling)",
    "a ceiling that is no number still prints the size " + repr(shell_budget.report("bytes", 900, "3 MB")),
)

with tempfile.TemporaryDirectory() as root:
    dashboard(root, FILES, {"files": 4, "bytes": size + 10, "gzip_bytes": 10**6})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = shell_budget.main(["--root", root])
    lines = out.getvalue().splitlines()
    expect(
        code == 0 and lines[1] == f"shell bytes: {size} of a ceiling of {size + 10}, 10 ({100 * 10 / (size + 10):.1f} % of the ceiling) left",
        "main prints the headroom and passes under the ceiling " + repr((code, lines)),
    )

with tempfile.TemporaryDirectory() as root:
    shell = SHELL.replace("</head>", '<script src="https://cdn.example/x.js"></script><script src="js/gone.js"></script></head>')
    problems, _, _ = dashboard(root, FILES, {"files": 9, "bytes": 10**6, "gzip_bytes": 10**6}, shell)
    expect(any("cdn.example" in p for p in problems), "a file from elsewhere cannot be measured, and fails " + repr(problems))
    expect(any("js/gone.js" in p and "missing" in p for p in problems), "a file the shell names that is missing fails " + repr(problems))

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": 4, "bytes": "3 MB", "gzip_bytes": 10**6})
    expect(any("`bytes` is not a whole number" in p for p in problems), "a budget that is no number fails " + repr(problems))

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": True, "bytes": size, "gzip_bytes": 10**6})
    expect(any("`files` is not a whole number" in p for p in problems), "a budget of true is no number (JSON true is an int in Python) " + repr(problems))

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": 4, "bytes": -1, "gzip_bytes": 10**6})
    expect(any("`bytes` is not a whole number of zero or more" in p for p in problems), "a negative ceiling fails " + repr(problems))
    expect(
        shell_budget.report("bytes", 900, -1) == "shell bytes: 900 (no valid ceiling)",
        "and prints no valid ceiling " + repr(shell_budget.report("bytes", 900, -1)),
    )

with tempfile.TemporaryDirectory() as root:
    problems, _, _ = dashboard(root, FILES, {"files": 5, "bytes": size, "gzip_bytes": 10**6})
    expect(any(p.startswith("files: the shell loads 4 files") and "says 5" in p and "lower it" in p for p in problems), "one file under the count fails: the budget is the count " + repr(problems))

print("%d failure(s)" % failures)
sys.exit(1 if failures else 0)
