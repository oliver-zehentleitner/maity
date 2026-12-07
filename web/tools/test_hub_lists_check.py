"""The hub word-list check of tools/check.py (check_hub_lists, tsk-808exssdj9wt): every element of
a JavaScript list is read or reported, and the hub's declarations are read from their syntax
trees, whatever their layout. Python standard library only: python3 web/tools/test_hub_lists_check.py
"""

import ast
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location("check", Path(__file__).with_name("check.py"))
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

failures = 0


def expect(ok, what, got=None):
    global failures
    if not ok:
        failures += 1
    print(("ok   " if ok else "FAIL ") + what + ("" if got is None else " " + repr(got)))


# The JavaScript side: each element read or reported.
items, line, problems = check._js_list('x();\nconst W = ["a", \'b\', `c`, "d\\"e"];\n', "W")
expect(items == ["a", "b", "c", "d\"e"] and line == 2 and problems == [],
       "a list of double-, single-quoted and template strings is read whole", (items, line, problems))

items, line, problems = check._js_list('const W = [\n  "a",\n  ...OTHER,\n  y,\n  f("z"),\n  `t${n}`,\n];\n', "W")
expect(items == ["a"] and [at for at, _ in problems] == [3, 4, 5, 6],
       "a spread, a name, a call and a template with ${} are each reported at their own line", problems)

items, _, problems = check._js_list('const W = [\n  "a", // "b" is gone\n  /* "c", */ "d",\n];\n', "W")
expect(items == ["a", "d"] and problems == [], "a comment hides no entry: Node does not read it either", items)

items, _, problems = check._js_list('const W = ["a", "b"', "W")
expect(problems and problems[-1][1] == "the list is not closed", "a list left open is reported", problems)

expect(check._js_list("const V = [];", "W") == (None, 1, []), "a script without the list says so")

roles, line, problems = check._js_builtin_roles(
    "const BUILTIN_ROLES = [\n"
    "  { name: 'coder', description: \"name: not a key\", scopes: [\"a\", 'b'] },\n"
    "  { name: \"ops\", scopes: [\"a\", MORE] },\n"
    "];\n")
expect(roles == {"coder": {"a", "b"}, "ops": {"a"}} and line == 1 and [at for at, _ in problems] == [3],
       "built-in roles: quoted names and scopes read, a name inside a text is no key, a bare name reported",
       (roles, problems))


# The hub side: the syntax tree, whatever the layout.
def excluded(source):
    return check._excluded_roles(ast.parse(source).body[0].value)


expect(excluded('WORK_ROLES = tuple(role for role in ROLES if role not in ("ops", "proxy", "manager"))\n')
       == ["ops", "proxy", "manager"], "WORK_ROLES on one line")
expect(excluded('WORK_ROLES = tuple(\n    role\n    for role in ROLES\n    if role not in (\n        "ops",\n'
                '        "proxy",\n    )\n)\n') == ["ops", "proxy"],
       "WORK_ROLES with a line break after each parenthesis reads the same roles")
expect(excluded('WORK_ROLES = tuple(r for r in OTHER if r not in ("ops",))\n') is None,
       "WORK_ROLES over another list is not read as the roles'")


def run(edit_hub=None, edit_api=None):
    """check_hub_lists on copies of the real hub sources and scripts, one of them edited; the
    findings it gives."""
    with tempfile.TemporaryDirectory() as tmp:
        web = os.path.join(tmp, "web")
        os.makedirs(os.path.join(web, "js"))
        for name in ("api.js", "app.js"):
            shutil.copy(os.path.join(check.ROOT, "js", name), os.path.join(web, "js", name))
        files = {}
        for key, path in check.HUB_SRC_FILES.items():
            files[key] = os.path.join(tmp, os.path.basename(path))
            shutil.copy(path, files[key])
        if edit_hub:
            key, old, new = edit_hub
            text = Path(files[key]).read_text(encoding="utf-8")
            assert old in text, old
            Path(files[key]).write_text(text.replace(old, new, 1), encoding="utf-8")
        if edit_api:
            old, new = edit_api
            path = Path(web, "js", "api.js")
            text = path.read_text(encoding="utf-8")
            assert old in text, old
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
        saved = check.ROOT, dict(check.HUB_SRC_FILES), list(check.findings)
        check.ROOT = web
        check.HUB_SRC_FILES.update(files)
        del check.findings[:]
        try:
            check.check_hub_lists()
            return list(check.findings)
        finally:
            check.ROOT = saved[0]
            check.HUB_SRC_FILES.clear()
            check.HUB_SRC_FILES.update(saved[1])
            check.findings[:] = saved[2]


expect(run() == [], "the real lists of today pass", run())

got = run(edit_api=('const ROUTE_WORDS = ["agents", ', 'const ROUTE_WORDS = [\'calendar\', "agents", '))
expect(any("ROUTE_WORDS differs" in f and "'calendar'" in f for f in got),
       "a single-quoted route word is read and is a difference", got)

got = run(edit_api=('const ROUTE_WORDS = ["agents", ', "const ROUTE_WORDS = [...EXTRA, \"agents\", "))
expect(len(got) == 1 and "ROUTE_WORDS: unsupported element `...EXTRA`" in got[0] and got[0].startswith("js/api.js:"),
       "an element that is no string literal is a finding, so a partial read cannot pass", got)

scopes_src = Path(check.HUB_SRC_FILES["scopes"]).read_text(encoding="utf-8")
old_work = 'WORK_ROLES = tuple(role for role in ROLES if role not in ("ops", "proxy", "manager"))'
got = run(edit_hub=("scopes", old_work,
                    'WORK_ROLES = tuple(\n    role for role in ROLES\n    if role not in ("ops", "proxy", "manager")\n)'))
expect(got == [], "WORK_ROLES reformatted over several lines in scopes.py changes nothing", got)

line = scopes_src[:scopes_src.index(old_work)].count("\n") + 1
got = run(edit_hub=("scopes", old_work, 'WORK_ROLES = ("coder",)'))
expect(len(got) == 1 and got[0].endswith("check_hub_lists reads") and (":%d: WORK_ROLES" % line) in got[0]
       and "scopes.py" in got[0], "WORK_ROLES in another form: a finding in scopes.py at its own line", got)

got = run(edit_hub=("scopes", old_work, 'WORK_ROLES_GONE = ()'))
expect(len(got) == 1 and "scopes.py:1:" in got[0], "WORK_ROLES missing: a finding in scopes.py, line 1 (no declaration)", got)

got = run(edit_hub=("paths", "RESERVED_FIRST = frozenset(", "RESERVED_GONE = frozenset("))
expect(len(got) == 1 and "paths.py:1: no module-level `RESERVED_FIRST = ...`" in got[0],
       "RESERVED_FIRST missing: a finding in paths.py naming it", got)

roles, _, problems = check._js_builtin_roles(
    "const BUILTIN_ROLES = [\n"
    "  { name: \"a\", scopes: [\"x\"] },\n"
    "  { name: \"a\", scopes: [\"y\"] },\n"
    "  { name: \"r&d.2 \\u00e9\", scopes: [] },\n"
    "];\n")
expect(roles.get("a") == {"x"} and [(at, t) for at, t in problems] == [(3, "role a listed twice")],
       "built-in roles: a role listed twice is a finding, the first kept, never read over", (roles, problems))
expect("r&d.2 u00e9" in roles,
       "built-in roles: a name of any characters is read, none skipped for its character class", sorted(roles))

# MAINTENANCE_OPEN: the whole regex held to its shape.
MAIL = 'r"|/mail/sign-in/[^/]+"'
got = run(edit_hub=("middleware", MAIL, 'r"|/mail/sign-in/[^/]+|/api/v1/admin/users"'))
expect(len(got) == 1 and "middleware.py:142: MAINTENANCE_OPEN is not" in got[0] and "nothing after the mail sign-in branch" in got[0],
       "an alternative appended after the mail sign-in branch is a finding at the declaration", got)
got = run(edit_hub=("middleware", MAIL, 'r"|/api/v1/admin/users|/mail/sign-in/[^/]+"'))
expect(len(got) == 1 and "middleware.py:142: MAINTENANCE_OPEN is not" in got[0],
       "an alternative put between the API group and the mail branch closes the group early: a finding", got)
got = run(edit_hub=("middleware", "maintenance|bootstrap|admin", "maintenance|admin"))
expect(len(got) == 1 and "middleware.py:142: MAINTENANCE_OPEN lets no `bootstrap` through" in got[0],
       "bootstrap missing from the hub's alternatives is a finding, not stripped from nothing", got)
got = run(edit_hub=("middleware", "maintenance|bootstrap|admin", "maintenance|bootstrap|users|admin"))
expect(len(got) == 1 and got[0].startswith("js/api.js:") and "MAINTENANCE_OPEN is (" in got[0],
       "an API alternative the fixture lacks is a difference", got)
expect(check._top_level_alternatives("a|b(c|d)|e") == ["a", "b(c|d)", "e"] and check._top_level_alternatives("a)|b") is None
       and check._top_level_alternatives("(a") is None, "alternatives split outside nested groups only")

print("all ok" if not failures else "%d failure(s)" % failures)
sys.exit(1 if failures else 0)
