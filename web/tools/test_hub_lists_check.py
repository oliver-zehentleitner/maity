"""The hub word-list check of tools/check.py (check_hub_lists, tsk-808exssdj9wt): literal canonical
lists only. Each JavaScript copy is read in its one written form and every other shape is a
finding with its line, one case per refused shape; the hub's declarations are read from their
syntax trees, whatever their layout. Python standard library only:
python3 web/tools/test_hub_lists_check.py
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


# --- JavaScript word lists: the canonical form, and one refusal per other shape.
words, line, problem = check._js_list('  x();\n  const W = ["a", "b-c",\n    "d2"];\n', "W")
expect(words == ["a", "b-c", "d2"] and line == 2 and problem is None,
       "a canonical list over two lines is read whole", (words, line, problem))
expect(check._js_list("  const V = [];", "W") == (None, 1, None), "a script without the list says so")
expect(check._js_list("  const W = [];", "W")[0] == [], "an empty list is read as empty")


def refused(src, what, at):
    words, _, problem = check._js_list(src, "W")
    expect(words is None and problem is not None and problem[0] == at, "refused: " + what, problem)


refused('  const W = ["a",\n    "b\\-c"];\n', "an escape in an entry", 2)
refused('  const W = ["a",\n    \'b\'];\n', "a single-quoted entry", 2)
refused('  const W = ["a",\n    `b`];\n', "a template entry", 2)
refused('  const W = ["a", ,\n    "b"];\n', "a sparse slot (two commas)", 1)
refused('  const W = ["a",\n    "b",\n  ];\n', "a trailing comma", 3)
refused('  const W = ["a",\n    ...OTHER];\n', "a spread", 2)
refused('  const W = ["a",\n    f("z")];\n', "a call", 2)
refused('  const W = ["a",\n    // "b" is gone\n    "c"];\n', "a comment", 2)
refused('  const W = ["a", "B"];\n', "an upper-case word", 1)
refused('  const W = ["a", "b"\n  const V = ["c"];\n', "a list left open", 1)
# The one declaration, at the scripts' indentation: a commented-out copy that matches the hub above
# a drifted live one, a second live one, or one off its line, each refused, never the first read.
refused('  // const W = ["a"];\n  const W = ["b"];\n', "a commented-out copy above the live list", 2)
refused('  const W = ["a"];\n  const W = ["b"];\n', "a second declaration", 2)
refused('  x(); const W = ["a"];\n', "a declaration that is no line of its own", 1)

# --- BUILTIN_ROLES: one role per object, one key per line, name first and scopes last.
ROLES_OK = ('  const BUILTIN_ROLES = [\n'
            '    {\n      name: "coder",\n      description: "name: not a key, \\"quoted\\"",\n'
            '      scopes: ["project:read", "tasks:write"],\n    },\n'
            '    {\n      name: "ops",\n      scopes: [],\n    },\n'
            '  ];\n')
roles, line, problems = check._js_builtin_roles(ROLES_OK)
expect(roles == {"coder": {"project:read", "tasks:write"}, "ops": set()} and line == 1 and problems == [],
       "built-in roles in their canonical layout are read, a description that says name: is text", (roles, problems))


def roles_refused(src, what, at):
    _, _, problems = check._js_builtin_roles(src)
    expect(any(p[0] == at for p in problems), "built-in roles refused: " + what, problems)


roles_refused(ROLES_OK.replace('      scopes: [],\n', ''), "a role without scopes", 9)
roles_refused(ROLES_OK.replace('    {\n      name: "ops",', '    ...MORE,\n    {\n      name: "ops",'), "a spread", 7)
roles_refused(ROLES_OK.replace('      scopes: [],\n', '      scopes: base(),\n'), "a call for the scopes", 9)
roles_refused(ROLES_OK.replace('      scopes: [],\n', '      scopes: [...MORE],\n'), "a spread in the scopes", 9)
roles_refused(ROLES_OK.replace('      scopes: [],\n', '      scopes: ["a",, "b"],\n'), "a sparse slot in the scopes", 9)
roles_refused(ROLES_OK.replace('      scopes: [],\n', '      scopes: ["a\\:b"],\n'), "an escape in a scope", 9)
roles_refused(ROLES_OK.replace('      name: "ops",\n      scopes: [],\n', '      scopes: [],\n      name: "ops",\n'),
              "the name not first", 8)
roles_refused(ROLES_OK.replace('      name: "ops",\n      scopes: [],\n', '      name: "ops",\n      scopes: [],\n      guide: "x",\n'),
              "a key after the scopes", 10)
roles_refused(ROLES_OK.replace('"ops"', '"coder"'), "a role listed twice", 8)
roles_refused(ROLES_OK.replace('  ];\n', ''), "the list left open", 11)
roles_refused(ROLES_OK.replace('      name: "ops",', '      name: OPS,'), "a role name that is no word literal", 8)
roles_refused(ROLES_OK.replace('      name: "ops",\n', '      name: "ops",\n      name: "coder",\n'),
              "a second name in one role (the page reads the last)", 9)
roles_refused(ROLES_OK.replace('      name: "ops",\n', '      name: "ops",\n      title: "x",\n'),
              "a text key other than description and guide", 9)
roles_refused('  // const BUILTIN_ROLES = [\n' + ROLES_OK, "a commented-out copy of the list", 2)
twice, _, _ = check._js_builtin_roles(ROLES_OK.replace('"ops"', '"coder"'))
expect(twice.get("coder") == {"project:read", "tasks:write"}, "a role listed twice keeps the first, never read over", twice)


# --- The hub side: the syntax tree, whatever the layout.
def excluded(source):
    return check._excluded_roles(ast.parse(source).body[0].value)


expect(excluded('WORK_ROLES = tuple(role for role in ROLES if role not in ("ops", "proxy", "manager"))\n')
       == ["ops", "proxy", "manager"], "WORK_ROLES on one line")
expect(excluded('WORK_ROLES = tuple(\n    role\n    for role in ROLES\n    if role not in (\n        "ops",\n'
                '        "proxy",\n    )\n)\n') == ["ops", "proxy"],
       "WORK_ROLES with a line break after each parenthesis reads the same roles")
expect(excluded('WORK_ROLES = tuple(r for r in OTHER if r not in ("ops",))\n') is None,
       "WORK_ROLES over another list is not read as the roles'")


def run(edit_hub=None, edit_api=None, edit_settings=None, edit_trust=None):
    """check_hub_lists on copies of the real hub sources and scripts, one of them edited; the
    findings it gives."""
    with tempfile.TemporaryDirectory() as tmp:
        web = os.path.join(tmp, "web")
        os.makedirs(os.path.join(web, "js"))
        for name in ("api.js", "app.js", "project-settings.js", "trust.js"):
            shutil.copy(os.path.join(check.ROOT, "js", name), os.path.join(web, "js", name))
        if edit_settings:
            old, new = edit_settings
            path = Path(web, "js", "project-settings.js")
            text = path.read_text(encoding="utf-8")
            assert old in text, old
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
        if edit_trust:
            old, new = edit_trust
            path = Path(web, "js", "trust.js")
            text = path.read_text(encoding="utf-8")
            assert old in text, old
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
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


expect(run() == [], "the real lists of today pass, every copy equal to the hub's", run())

ROUTE = 'const ROUTE_WORDS = ["agents", '
got = run(edit_api=(ROUTE, 'const ROUTE_WORDS = [\'calendar\', "agents", '))
expect(len(got) == 1 and "ROUTE_WORDS is not in the canonical form" in got[0] and "`'calendar'`" in got[0],
       "a single-quoted route word is a finding, never dropped unread", got)
got = run(edit_api=(ROUTE, 'const ROUTE_WORDS = ["calendar", "agents", '))
expect(len(got) == 1 and "ROUTE_WORDS differs" in got[0] and "has ['calendar']" in got[0],
       "a route word the hub does not have is a difference", got)
got = run(edit_api=(ROUTE, 'const ROUTE_WORDS = [...EXTRA, "agents", '))
expect(len(got) == 1 and "`...EXTRA` is not a double-quoted word" in got[0] and got[0].startswith("js/api.js:"),
       "an element that is no word literal is a finding, so a partial read cannot pass", got)
api_src = Path(check.ROOT, "js", "api.js").read_text(encoding="utf-8")
live_line = api_src[:api_src.index("  " + ROUTE)].count("\n") + 1
hub_copy = " ".join(api_src[api_src.index(ROUTE):api_src.index("];", api_src.index(ROUTE)) + 2].split())  # one line
got = run(edit_api=("  " + ROUTE, "  // " + hub_copy + '\n  const ROUTE_WORDS = ["calendar", "agents", '))
expect(len(got) == 1 and got[0].startswith("js/api.js:%d:" % (live_line + 1)) and "`const ROUTE_WORDS` stands 2 times" in got[0],
       "a commented-out copy equal to the hub above a drifted live list is a finding, never the copy compared", got)
got = run(edit_api=("const ORG_RESERVED = [\"account\", ", 'const ORG_RESERVED = ["p", "account", '))
expect(len(got) == 1 and "ORG_RESERVED differs" in got[0] and "has ['p']" in got[0],
       "a reserved handle the hub does not reserve is a difference (no drift is accepted any more)", got)

scopes_src = Path(check.HUB_SRC_FILES["scopes"]).read_text(encoding="utf-8")
old_work = 'WORK_ROLES = tuple(role for role in ROLES if role not in ("ops", "proxy", "manager"))'
got = run(edit_hub=("scopes", old_work,
                    'WORK_ROLES = tuple(\n    role for role in ROLES\n    if role not in ("ops", "proxy", "manager")\n)'))
expect(got == [], "WORK_ROLES reformatted over several lines in scopes.py changes nothing", got)
line = scopes_src[:scopes_src.index(old_work)].count("\n") + 1
got = run(edit_hub=("scopes", old_work, 'WORK_ROLES = ("coder",)'))
expect(len(got) == 1 and (":%d: WORK_ROLES" % line) in got[0] and "scopes.py" in got[0],
       "WORK_ROLES in another form: a finding in scopes.py at its own line", got)
got = run(edit_hub=("scopes", old_work, 'WORK_ROLES_GONE = ()'))
expect(len(got) == 1 and "scopes.py:1:" in got[0], "WORK_ROLES missing: a finding in scopes.py, line 1 (no declaration)", got)
got = run(edit_hub=("paths", "RESERVED_FIRST = frozenset(", "RESERVED_GONE = frozenset("))
expect(len(got) == 1 and "paths.py:1: no module-level `RESERVED_FIRST = ...`" in got[0],
       "RESERVED_FIRST missing: a finding in paths.py naming it", got)

# --- BUILTIN_ROLES whose declaration is not canonical: the one finding at its cause, no second
# "no `const BUILTIN_ROLES`" at line 1 (nsje's P3 on PR 2531).
ROLES_DECL = "  const BUILTIN_ROLES = [\n"
roles_line = api_src[:api_src.index(ROLES_DECL)].count("\n") + 1
for what, new, at in (
    ("a declaration that is no line of its own", "  x(); const BUILTIN_ROLES = [\n", roles_line),
    ("a commented-out copy above it", "  // const BUILTIN_ROLES = [\n" + ROLES_DECL, roles_line + 1),
):
    got = run(edit_api=(ROLES_DECL, new))
    expect(len(got) == 1 and got[0].startswith("js/api.js:%d: BUILTIN_ROLES is not in the canonical form" % at),
           "BUILTIN_ROLES refused once, at its cause: " + what, got)
got = run(edit_api=(ROLES_DECL, "  const BUILTIN_ROLES_GONE = [\n"))
expect(len(got) == 1 and got[0].startswith("js/api.js:1: no `const BUILTIN_ROLES = [...]`"),
       "BUILTIN_ROLES missing: the one finding that says so, at line 1", got)

# --- GOVERNANCE and HUMAN_ONLY: scope words, held to scopes.py both ways.
GOV = 'const GOVERNANCE = ["tasks:review", '
HO = 'const HUMAN_ONLY = ["project:admin", '
got = run(edit_api=(GOV, 'const GOVERNANCE = ["line:lead", "tasks:review", '))
expect(len(got) == 1 and "GOVERNANCE differs" in got[0] and "has ['line:lead']" in got[0],
       "a governance scope the hub does not add is a difference", got)
got = run(edit_api=(HO, 'const HUMAN_ONLY = ['))
expect(len(got) == 1 and "HUMAN_ONLY differs" in got[0] and "lacks ['project:admin']" in got[0],
       "a human-only scope the copy lacks is a difference", got)
got = run(edit_hub=("scopes", 'HUMAN_ONLY = {"project:admin", ', 'HUMAN_ONLY = {"tasks:admin", "project:admin", '))
expect(len(got) == 1 and "HUMAN_ONLY differs" in got[0] and "lacks ['tasks:admin']" in got[0],
       "a scope the hub makes human-only that the copy lacks is a difference", got)
got = run(edit_api=(GOV, 'const GOVERNANCE = [...MORE, "tasks:review", '))
expect(len(got) == 1 and "GOVERNANCE is not in the canonical form" in got[0],
       "a governance copy that is no list of scope literals is a finding, never parsed", got)
got = run(edit_hub=("scopes", "GOVERNANCE = (", "GOVERNANCE_GONE = ("))
expect(len(got) == 1 and "scopes.py:1: no module-level `GOVERNANCE = ...`" in got[0],
       "GOVERNANCE missing in scopes.py: a finding there naming it", got)

# --- PATCH_HUMANS_ONLY_POLICY: policy field words, held to routes/projects.py HUMANS_ONLY_POLICY both ways.
POL = 'const PATCH_HUMANS_ONLY_POLICY = ["spawn_consent_by", '
got = run(edit_api=(POL, 'const PATCH_HUMANS_ONLY_POLICY = ["badge", "spawn_consent_by", '))
expect(len(got) == 1 and "PATCH_HUMANS_ONLY_POLICY differs" in got[0] and "has ['badge']" in got[0],
       "a humans-only policy field the hub does not have is a difference", got)
got = run(edit_api=(POL, 'const PATCH_HUMANS_ONLY_POLICY = ['))
expect(len(got) == 1 and "PATCH_HUMANS_ONLY_POLICY differs" in got[0] and "lacks ['spawn_consent_by']" in got[0],
       "a humans-only policy field the copy lacks is a difference", got)
got = run(edit_hub=("projects", 'HUMANS_ONLY_POLICY = {\n    "spawn_consent_by",', 'HUMANS_ONLY_POLICY = {\n    "badge",\n    "spawn_consent_by",'))
expect(len(got) == 1 and "PATCH_HUMANS_ONLY_POLICY differs" in got[0] and "lacks ['badge']" in got[0],
       "a policy field the hub makes humans-only that the copy lacks is a difference", got)
got = run(edit_api=(POL, 'const PATCH_HUMANS_ONLY_POLICY = [...MORE, "spawn_consent_by", '))
expect(len(got) == 1 and "PATCH_HUMANS_ONLY_POLICY is not in the canonical form" in got[0],
       "a policy copy that is no list of field literals is a finding, never parsed", got)
got = run(edit_hub=("projects", "HUMANS_ONLY_POLICY = {", "HUMANS_ONLY_POLICY_GONE = {"))
expect(len(got) == 1 and "projects.py:1: no module-level `HUMANS_ONLY_POLICY = ...`" in got[0],
       "HUMANS_ONLY_POLICY missing in routes/projects.py: a finding there naming it", got)

# --- BUILTIN_ITEMS (js/project-settings.js): keys, their order and roles, held to rules.py BUILTIN_ITEMS.
ITEMS_OK = ('  const BUILTIN_ITEMS = {\n'
            '    a_b: [["coder", "reviewer"], () => M.t("settings.role_rules.item.a_b")],\n'
            '    c: [["tester"], () => M.t("settings.role_rules.item.c")],\n'
            '  };\n')
items, line, problems = check._js_builtin_items(ITEMS_OK)
expect(items == [("a_b", ["coder", "reviewer"]), ("c", ["tester"])] and line == 1 and problems == [],
       "built-in items in their canonical layout are read in order", (items, problems))


def items_refused(src, what, at):
    _, _, problems = check._js_builtin_items(src)
    expect(any(p[0] == at for p in problems), "built-in items refused: " + what, problems)


items_refused(ITEMS_OK.replace('item.c")', 'item.a_b")'), "words read from another item's key", 3)
items_refused(ITEMS_OK.replace('    c: [["tester"]', '    a_b: [["tester"]').replace('item.c")', 'item.a_b")'), "an item listed twice", 3)
items_refused(ITEMS_OK.replace('[["tester"]', '[[...MORE]'), "a spread in the roles", 3)
items_refused(ITEMS_OK.replace('    c: [["tester"], () => M.t("settings.role_rules.item.c")],\n', '    ...MORE,\n'), "a spread", 3)
items_refused(ITEMS_OK.replace('  };\n', ''), "the object left open", 4)

SETTINGS_FIX = '    fix_has_test: [["coder", "reviewer", "tester"], '
got = run(edit_settings=(SETTINGS_FIX, '    fix_has_test: [["coder", "reviewer"], '))
expect(len(got) == 1 and got[0].startswith("js/project-settings.js:") and "BUILTIN_ITEMS fix_has_test is for ['coder', 'reviewer']" in got[0],
       "an item whose roles differ from the hub's is a difference", got)
got = run(edit_hub=("rules", '    "catalog_texts": (', '    "new_item": (\n        ("coder",),\n        "x",\n    ),\n    "catalog_texts": ('))
expect(len(got) == 1 and "BUILTIN_ITEMS lists" in got[0] and "'new_item'" in got[0],
       "an item the hub adds that the copy lacks is a difference", got)
got = run(edit_settings=("    no_duplication: ", "    card_scope_moved: "))
expect(any("is not `<key>" in g or "reads its words from the key" in g for g in got),
       "an item whose key and catalog key differ is a finding", got)
got = run(edit_hub=("rules", "BUILTIN_ITEMS: dict", "BUILTIN_ITEMS_GONE: dict"))
expect(len(got) == 1 and "rules.py:1: BUILTIN_ITEMS is not a dict" in got[0],
       "BUILTIN_ITEMS missing in rules.py: a finding there naming it", got)

# --- MAINTENANCE_OPEN: re.compile of one string, the two exceptions at their fixed places.
MAIL = 'r"|/mail/sign-in/[^/]+"'
middleware_src = Path(check.HUB_SRC_FILES["middleware"]).read_text(encoding="utf-8")
AT = "middleware.py:%d:" % (middleware_src[:middleware_src.index("MAINTENANCE_OPEN = re.compile(")].count("\n") + 1)
for what, edit in (
    ("an alternative appended after the mail sign-in branch", (MAIL, 'r"|/mail/sign-in/[^/]+|/api/v1/admin/users"')),
    ("an alternative between the API group and the mail branch", (MAIL, 'r"|/api/v1/admin/users|/mail/sign-in/[^/]+"')),
    ("bootstrap missing", ("maintenance|bootstrap|admin", "maintenance|admin")),
    ("bootstrap moved from its place", ("maintenance|bootstrap|admin", "maintenance|admin|bootstrap")),
    ("flags as a second argument", (MAIL + "\n)", MAIL + ",\n    re.I,\n)")),
    ("flags as a keyword", (MAIL + "\n)", MAIL + ",\n    flags=re.I,\n)")),
):
    got = run(edit_hub=("middleware",) + edit)
    expect(len(got) == 1 and AT in got[0], "MAINTENANCE_OPEN refused: " + what, got)
got = run(edit_hub=("middleware", "maintenance|bootstrap|admin", "maintenance|bootstrap|users|admin"))
expect(len(got) == 1 and got[0].startswith("js/api.js:") and "MAINTENANCE_OPEN is (" in got[0],
       "MAINTENANCE_OPEN: an API alternative the fixture lacks is a difference", got)
got = run(edit_api=("const MAINTENANCE_OPEN = /^\\/(health|", "const MAINTENANCE_OPEN = /^\\/(health\\\\|"))
expect(len(got) == 1 and got[0].startswith("js/api.js:") and "no escape but" in got[0],
       "MAINTENANCE_OPEN: an escaped backslash in the fixture's regex is refused, not decoded", got)
MO = "const MAINTENANCE_OPEN = /^\\/(health|"
mo_line = api_src[:api_src.index(MO)].count("\n") + 1
got = run(edit_api=("  " + MO, "  // const MAINTENANCE_OPEN = /^\\/(health|maintenance|other)$/;\n  " + MO))
expect(len(got) == 1 and got[0].startswith("js/api.js:%d:" % (mo_line + 1)) and "`const MAINTENANCE_OPEN` stands 2 times" in got[0],
       "MAINTENANCE_OPEN: a commented-out copy above the live regex is a finding, never the copy compared", got)

# --- COUNTS_AS: the security teams and the roles they count as, js/trust.js against scopes.py.
CA = 'const COUNTS_AS = { "red-team": "tester", "blue-team": "coder", "purple-team": "reviewer" };'
got = run(edit_trust=(CA, 'const COUNTS_AS = { "red-team": "tester", "blue-team": "reviewer", "purple-team": "reviewer" };'))
expect(len(got) == 1 and got[0].startswith("js/trust.js:") and "COUNTS_AS is" in got[0],
       "COUNTS_AS: a team counting as another role in the web is a difference", got)
got = run(edit_hub=("scopes", '"blue-team": "coder"', '"blue-team": "coder", "green-team": "writer"'))
expect(len(got) == 1 and got[0].startswith("js/trust.js:") and "green-team" in got[0],
       "COUNTS_AS: a team the hub adds and the web lacks is a difference", got)
got = run(edit_trust=(CA, CA.replace('"red-team"', "'red-team'")))
expect(len(got) == 1 and "COUNTS_AS is not in the canonical form" in got[0],
       "COUNTS_AS: a single-quoted key is a finding, never read past", got)
got = run(edit_trust=("  " + CA, "  // " + CA + "\n  " + CA))
expect(len(got) == 1 and "stands 2 times" in got[0],
       "COUNTS_AS: a commented-out copy above the live mapping is a finding", got)
got = run(edit_hub=("scopes", 'COUNTS_AS = {"red-team": "tester"', 'COUNTS_AS = {"red-team": ["tester"]'))
expect(len(got) == 1 and "scopes.py" in got[0] and "COUNTS_AS is not a dict" in got[0],
       "COUNTS_AS: a hub mapping that is no dict literal is a finding", got)

print("all ok" if not failures else "%d failure(s)" % failures)
sys.exit(1 if failures else 0)
