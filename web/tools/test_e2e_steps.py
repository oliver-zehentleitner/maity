"""The e2e step registry (e2e_steps.py) and e2e.py's registrations, without a browser.

e2e.py imports Playwright at the top, so its registrations are read from its
syntax tree and replayed into the real registry: a key two steps share fails
here as it would at e2e.py's import. Also failed: a step registered and called
directly as well (it would run twice), a function shaped like a step,
(run, page) or (run, browser), that is neither registered nor called (it would
never run), a step whose needs or target do not fit its parameters, and a
dispatch (SCENARIO.run, scenario(), ROUNDS.run) that is not exactly once on a
normal run's path.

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
TARGET_OF = {"scenario": "page", "rounds": "browser"}  # what each of e2e.py's registries runs on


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
            if deco.keywords:
                problems.append(f"{node.name} (line {node.lineno}): step() takes the key and the needs by position only")
                continue
            required_kw = [a.arg for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults) if d is None]
            if required_kw:
                problems.append(f"{node.name} (line {node.lineno}): required keyword-only {required_kw}, which no run passes")
            target = TARGET_OF.get(steps.name)
            if target and params[1:2] != [target]:
                problems.append(f"{node.name} (line {node.lineno}): a {steps.name} step takes (run, {target}, ...), not {params[:2]}")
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
    for var in registries:
        runs = len(calls_of(tree, var, "run"))
        if runs != 1:
            problems.append(f"{var} is run {runs} times in the file, not once")
    return registries, problems


def calls_of(tree: ast.AST, owner: str | None, name: str) -> list[ast.Call]:
    """Every call `owner.name(...)` (or `name(...)` when owner is None) anywhere in `tree`."""
    found = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if owner is None and isinstance(f, ast.Name) and f.id == name:
            found.append(n)
        elif (owner is not None and isinstance(f, ast.Attribute) and f.attr == name
              and isinstance(f.value, ast.Name) and f.value.id == owner):
            found.append(n)
    return found


def live(body: list, out: list) -> bool:
    """The statements a normal run passes, in order, appended to `out`.

    The rule: a function's statements one after another, and into the body of a
    `with` or a `try` (where the run goes when nothing fails), up to the first
    `return` or `raise`. Not into an `if`, a loop, an `except`, a `finally` or a
    nested def: a dispatch there may not run, or may run more than once. Returns
    False once the path has ended."""
    for stmt in body:
        out.append(stmt)
        if isinstance(stmt, (ast.With, ast.Try)):
            if not live(stmt.body, out):
                return False
        elif isinstance(stmt, (ast.Return, ast.Raise)):
            return False
    return True


def is_call(stmt: ast.stmt, owner: str | None, name: str) -> bool:
    """The statement is the call itself, `owner.name(...)` or `name(...)`, not a call inside it."""
    return isinstance(stmt, ast.Expr) and any(c is stmt.value for c in calls_of(stmt, owner, name))


def dispatch_problems(source: str) -> list[str]:
    """e2e.py's two dispatches, each exactly once and where a normal run passes it.

    `SCENARIO.run(...)` is a statement on the live path of `scenario()`; `scenario(...)`
    and then `ROUNDS.run(...)` are statements on the live path of `main()`. Each of the
    three is called exactly once in the whole file, so none is duplicated elsewhere."""
    tree = ast.parse(source)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    problems = []
    for owner, name in (("SCENARIO", "run"), ("ROUNDS", "run"), (None, "scenario")):
        n = len(calls_of(tree, owner, name))
        if n != 1:
            problems.append(f"{(owner + '.') if owner else ''}{name}(...) is called {n} times in the file, not once")
    for fn in ("main", "scenario"):
        if fn not in funcs:
            problems.append(f"no function {fn}()")
    if problems:
        return problems
    path: list = []
    live(funcs["scenario"].body, path)
    if not any(is_call(s, "SCENARIO", "run") for s in path):
        problems.append("SCENARIO.run(...) is not a statement a normal run of scenario() passes")
    path = []
    live(funcs["main"].body, path)
    at_scenario = [i for i, s in enumerate(path) if is_call(s, None, "scenario")]
    at_rounds = [i for i, s in enumerate(path) if is_call(s, "ROUNDS", "run")]
    if not at_scenario:
        problems.append("scenario(...) is not a statement a normal run of main() passes")
    if not at_rounds:
        problems.append("ROUNDS.run(...) is not a statement a normal run of main() passes")
    if at_scenario and at_rounds and at_rounds[0] < at_scenario[0]:
        problems.append("ROUNDS.run(...) comes before scenario(...) in main()")
    return problems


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
    check("a ctx given to run is refused, not dropped",
          raises(lambda: Steps("t", ("ctx", "a")).run("R", "T", ctx=object()), ValueError) is not None)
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
    check("the e2e check finds a registry never run", "S is run 0 times in the file, not once" in text, text)

    _, problems = read(FORM_SOURCE)
    text = "\n".join(problems)
    check("the e2e check refuses keyword arguments to step()", "keyword_step (line" in text and "by position only" in text, text)
    check("the e2e check refuses a required keyword-only parameter", "kwonly_step (line" in text and "['extra']" in text, text)
    check("the e2e check finds a scenario step on a browser", "browser_step (line" in text and "(run, page, ...)" in text, text)
    check("the e2e check finds a round on a page", "page_round (line" in text and "(run, browser, ...)" in text, text)
    check("a keyword-only parameter with a default is fine", "fine_step" not in text, text)


FORM_SOURCE = '''
SCENARIO = Steps("scenario", ("ctx", "a"))
ROUNDS = Steps("rounds", ("work",))
@SCENARIO.step(100, needs="a")
def keyword_step(run, page, a): pass
@SCENARIO.step(200)
def kwonly_step(run, page, *, extra): pass
@SCENARIO.step(300)
def browser_step(run, browser): pass
@ROUNDS.step(100)
def page_round(run, page): pass
@SCENARIO.step(400)
def fine_step(run, page, *, extra=1): pass
SCENARIO.run(None, None)
ROUNDS.run(None, None)
'''

# The shape of e2e.py's two dispatches: main() calls scenario(), then the rounds, inside
# its try and with blocks; scenario() runs SCENARIO.
GOOD_DISPATCH = '''
SCENARIO = Steps("scenario", ("ctx",))
ROUNDS = Steps("rounds", ("work",))
def main():
    run = page = browser = None
    try:
        with open("x") as f:
            try:
                scenario(run, page)
                ROUNDS.run(run, browser, work=1)
            except Exception:
                raise
    finally:
        pass
    return 0
def scenario(run, page):
    """Every step."""
    SCENARIO.run(run, page)
'''
SCENARIO_LINE = "    SCENARIO.run(run, page)\n"
ROUNDS_LINE = "                ROUNDS.run(run, browser, work=1)\n"
SCENARIO_CALL = "                scenario(run, page)\n"
DISPATCH_MUTANTS = {
    "the scenario dispatch twice": (SCENARIO_LINE, SCENARIO_LINE * 2, "SCENARIO.run(...) is called 2 times"),
    "the rounds dispatch twice": (ROUNDS_LINE, ROUNDS_LINE * 2, "ROUNDS.run(...) is called 2 times"),
    "scenario() called twice": (SCENARIO_CALL, SCENARIO_CALL * 2, "scenario(...) is called 2 times"),
    "the scenario dispatch removed": (SCENARIO_LINE, "    pass\n", "SCENARIO.run(...) is called 0 times"),
    "the rounds dispatch removed": (ROUNDS_LINE, "                pass\n", "ROUNDS.run(...) is called 0 times"),
    "scenario() never called": (SCENARIO_CALL, "                pass\n", "scenario(...) is called 0 times"),
    "the rounds dispatch under if False": (ROUNDS_LINE, "                if False:\n    " + ROUNDS_LINE,
                                           "ROUNDS.run(...) is not a statement a normal run of main() passes"),
    "the rounds dispatch in an except": (ROUNDS_LINE, "                pass\n            except KeyError:\n" + ROUNDS_LINE,
                                         "ROUNDS.run(...) is not a statement a normal run of main() passes"),
    "the rounds dispatch after a return": (ROUNDS_LINE, "                return 1\n" + ROUNDS_LINE,
                                           "ROUNDS.run(...) is not a statement a normal run of main() passes"),
    "the scenario dispatch after a return": (SCENARIO_LINE, "    return\n" + SCENARIO_LINE,
                                             "SCENARIO.run(...) is not a statement a normal run of scenario() passes"),
    "the scenario dispatch in a nested def": (SCENARIO_LINE, "    def later():\n    " + SCENARIO_LINE,
                                              "SCENARIO.run(...) is not a statement a normal run of scenario() passes"),
    "scenario() called in a loop": (SCENARIO_CALL, "                for _ in range(2):\n    " + SCENARIO_CALL,
                                    "scenario(...) is not a statement a normal run of main() passes"),
    "the rounds before the scenario": (SCENARIO_CALL + ROUNDS_LINE, ROUNDS_LINE + SCENARIO_CALL,
                                       "ROUNDS.run(...) comes before scenario(...) in main()"),
}


def dispatch_cases(check) -> None:
    said = dispatch_problems(GOOD_DISPATCH)
    check("the dispatch check passes e2e.py's shape", said == [], said)
    for name, (old, new, expected) in DISPATCH_MUTANTS.items():
        assert old in GOOD_DISPATCH, name
        said = dispatch_problems(GOOD_DISPATCH.replace(old, new, 1))
        check(f"the dispatch check finds {name}", any(expected in p for p in said), said)


def main() -> int:
    source = SOURCE.read_text(encoding="utf-8")
    registries, problems = read(source)
    dispatch = dispatch_problems(source)
    if "--list" in sys.argv:
        print("\n".join(listing(registries)))
        for problem in problems + dispatch:
            print("problem: " + problem, file=sys.stderr)
        return 1 if problems or dispatch else 0
    failed = 0

    def check(name: str, ok: bool, detail: object = "") -> None:
        nonlocal failed
        failed += not ok
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail}"))

    registry_cases(check)
    checker_cases(check)
    dispatch_cases(check)
    check("e2e.py has its SCENARIO and ROUNDS registries", set(registries) == {"SCENARIO", "ROUNDS"}, sorted(registries))
    check("e2e.py's steps: unique keys, needs and targets that fit, none run outside its registry",
          not problems, "\n  " + "\n  ".join(problems))
    check("e2e.py's dispatches: SCENARIO in scenario(), then ROUNDS in main(), each once on a normal run's path",
          not dispatch, "\n  " + "\n  ".join(dispatch))
    counts = {s.name: len(s.plan()) for s in registries.values()}
    print(f"     {counts}")
    if failed:
        print(f"{failed} failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
