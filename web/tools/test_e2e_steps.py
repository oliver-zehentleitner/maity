"""The e2e step registry (e2e_steps.py) and e2e.py's registrations, without a browser.

e2e.py imports Playwright at the top, so its registrations are read from its
syntax tree and replayed into the real registry: a key two steps share fails
here as it would at e2e.py's import. Also failed: a step registered and called
directly as well (it would run twice), a function shaped like a step,
(run, page) or (run, browser), that is neither registered nor called (it would
never run), and a step whose needs do not fit its parameters.

  python3 web/tools/test_e2e_steps.py          the checks (make check)
  python3 web/tools/test_e2e_steps.py --list   the steps as they run, with their keys (make e2e-steps)

Python standard library only.
"""

import ast
import sys
from pathlib import Path

from e2e_steps import Steps

SOURCE = Path(__file__).with_name("e2e.py")
TARGETS = ("page", "browser")


def read(source: str) -> tuple[dict, list[str]]:
    """Replay the registrations in `source` into real registries: (registries by name, problems)."""
    tree = ast.parse(source)
    registries: dict[str, Steps] = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == "Steps"):
            name, fields = (ast.literal_eval(a) for a in node.value.args)
            registries[node.targets[0].id] = Steps(name, fields)
    problems = []
    registered: dict[str, str] = {}
    shapes: dict[str, ast.FunctionDef] = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        params = [a.arg for a in node.args.posonlyargs + node.args.args]
        for deco in node.decorator_list:
            if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)
                    and isinstance(deco.func.value, ast.Name) and deco.func.value.id in registries
                    and deco.func.attr == "step"):
                continue
            steps = registries[deco.func.value.id]
            try:
                args = [ast.literal_eval(a) for a in deco.args]
                stub = lambda *a: None  # noqa: E731
                stub.__name__ = node.name
                stub.params = params
                steps.step(*args)(stub)
            except (ValueError, TypeError) as exc:
                problems.append(f"{node.name} (line {node.lineno}): {exc}")
                continue
            registered[node.name] = steps.name
            if len(params) != 2 + len(args) - 1:
                problems.append(f"{node.name} takes {params}, its registration gives (run, target, *{args[1:]})")
        if node.name not in registered and len(params) >= 2 and params[0] == "run" and params[1] in TARGETS:
            shapes[node.name] = node
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    for name, steps_name in registered.items():
        if name in used:
            problems.append(f"{name} is a {steps_name} step and is also named elsewhere: it would run twice")
    for name, node in shapes.items():
        if name not in used:
            problems.append(f"{name} (line {node.lineno}) looks like a step but is neither registered nor called")
    ran = {n.func.value.id for n in ast.walk(tree) if isinstance(n, ast.Call)
           and isinstance(n.func, ast.Attribute) and n.func.attr == "run" and isinstance(n.func.value, ast.Name)}
    for var in registries:
        if var not in ran:
            problems.append(f"{var} is never run")
    return registries, problems


def listing(registries: dict) -> list[str]:
    lines = []
    for steps in registries.values():
        for order, fn, needs in steps.plan():
            lines.append(f"{order} {steps.name} {fn.__name__}({', '.join(fn.params[:2] + list(needs))})")
    return lines


def raises(fn, kind) -> str | None:
    try:
        fn()
    except kind as exc:
        return str(exc)
    return None


def registry_cases(check) -> None:
    s = Steps("t", ("ctx", "a"))

    def one(run, target):
        pass

    def two(run, target):
        pass

    s.step(20)(one)
    said = raises(lambda: s.step(20)(two), ValueError)
    check("a key two steps share stops the registration, naming both", bool(said) and "one" in said and "two" in said, said)
    check("the same step under a second key is refused", raises(lambda: s.step(30)(one), ValueError) is not None)
    check("an unknown need is refused", raises(lambda: s.step(40, "b"), ValueError) is not None)
    for bad in (0, -5, 1.5, True, "10"):
        check(f"the key {bad!r} is refused", raises(lambda bad=bad: s.step(bad), ValueError) is not None)

    calls = []
    r = Steps("t", ("ctx", "a"))

    @r.step(300, "a")
    def late(run, target, a):
        calls.append(("late", run, target, a))

    @r.step(100, "ctx")
    def first(run, target, ctx):
        calls.append(("first", run, target))
        ctx.a = "made"

    @r.step(200)
    def middle(run, target):
        calls.append(("middle", run, target))

    try:
        ctx = r.run("R", "T")
    except RuntimeError as exc:  # a run out of key order: `late` before `first` set its need
        ctx = exc
    check("steps run once each, by key, not by where they are defined",
          [c[0] for c in calls] == ["first", "middle", "late"], (calls, ctx))
    check("each step gets run, target and its needs", calls[-1:] == [("late", "R", "T", "made")], calls)
    check("the context comes back with what the steps set", getattr(ctx, "a", None) == "made", ctx)

    e = Steps("t", ("ctx", "a"))

    @e.step(1, "a")
    def needs_a(run, target, a):
        calls.append("needs_a")

    said = raises(lambda: e.run("R", "T"), RuntimeError)
    check("a need no earlier step set stops the run, naming it", bool(said) and "needs a" in said, said)
    check("an unknown context value given to run is refused", raises(lambda: Steps("t", ("a",)).run("R", "T", b=1), ValueError) is not None)
    check("given values reach the steps", Steps("t", ("a",)).run("R", "T", a=5).a == 5)


BAD_SOURCE = '''
S = Steps("s", ("ctx", "a"))
@S.step(100)
def first_step(run, page): pass
@S.step(100)
def clash_step(run, page): pass
@S.step(200, "a")
def wrong_arity(run, page): pass
@S.step(300)
def twice_step(run, page): pass
def forgotten_step(run, page): pass
def helper(run, page): pass
def caller(run, page):
    helper(run, page)
    twice_step(run, page)
'''


def checker_cases(check) -> None:
    _, problems = read(BAD_SOURCE)
    text = "\n".join(problems)
    check("the e2e check finds a shared key", "clash_step" in text and "order 100 is taken by first_step" in text, text)
    check("the e2e check finds needs that do not fit the parameters", "wrong_arity takes" in text, text)
    check("the e2e check finds a step also called directly", "twice_step is a s step and is also named elsewhere" in text, text)
    check("the e2e check finds a step that would never run", "forgotten_step (line" in text, text)
    check("a helper some step calls is no forgotten step", "helper" not in text, text)
    check("the e2e check finds a registry never run", "S is never run" in text, text)


def main() -> int:
    registries, problems = read(SOURCE.read_text(encoding="utf-8"))
    if "--list" in sys.argv:
        print("\n".join(listing(registries)))
        return 1 if problems else 0
    failed = 0

    def check(name: str, ok: bool, detail: object = "") -> None:
        nonlocal failed
        failed += not ok
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail}"))

    registry_cases(check)
    checker_cases(check)
    check("e2e.py has its SCENARIO and ROUNDS registries", set(registries) == {"SCENARIO", "ROUNDS"}, sorted(registries))
    check("e2e.py's steps: unique keys, needs that fit, each run exactly once", not problems, "\n  " + "\n  ".join(problems))
    counts = {s.name: len(s.plan()) for s in registries.values()}
    print(f"     {counts}")
    if failed:
        print(f"{failed} failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
