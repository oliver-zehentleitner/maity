"""The report commands: `report` with the git facts and pull request checks behind it, `gh`,
`glab`, `git push`, `ack` and `dormant`; split out of cli.py."""

from __future__ import annotations

import argparse
import dataclasses
import os
import re
import sys
from pathlib import Path
from typing import Any

from maity import (
    approvedhead,
    clonecheck,
    forgeurl,
    ghpr,
    gitfacts,
    gitpush,
    glabmr,
    hub,
    sign,
    state,
    textsafe,
)
from maity.commands.common import (
    _done,
    _outside,
)
from maity.names import FULL_NAME
from maity.session import (
    EXIT_ERROR,
    EXIT_OK,
    EXIT_REFUSED,
    NO_OPTIONS,
    LocalRefusal,
    Options,
    Session,
    UsageError,
    _err,
    _print_json,
)


def _report_body(facts: gitfacts.Facts, summary: str, done: bool) -> dict[str, Any]:
    pr = None
    if facts.pr is not None:
        pr = {
            "number": facts.pr.number,
            "url": facts.pr.url,
            "head": facts.pr.head,
            "state": facts.pr.state.lower(),
        }
    if pr is not None:
        pr_status, reason = "found", None
    elif facts.pr_unknown_reason is not None:
        pr_status, reason = "unknown", facts.pr_unknown_reason
    else:
        pr_status, reason = "none", None
    return {
        "summary": summary,
        "head": facts.head,
        "branch": facts.branch,
        "upstream": f"{facts.remote}/{facts.remote_branch}",
        "remote_head": facts.remote_head,
        "pr": pr,
        "pr_status": pr_status,
        "pr_unknown_reason": reason,
        "done": done,
    }


# §6.23: `why.ref` is `<path>#<id>` with a `.md` path; `why.none` a reason of 10 or more.
_WHY_REF = re.compile(r"^[^#\s][^#]*\.md#[^#\s]+$")
WHY_NONE_MIN = 10


def _why(args: argparse.Namespace) -> dict[str, str] | None:
    """`why` for a report from --why / --no-why, checked as the hub checks it (§6.23)."""
    if args.why is not None:
        ref = args.why.strip()
        if not _WHY_REF.match(ref) or ref.startswith("/"):
            raise UsageError(
                "--why takes <path>#<id>: the context/ file relative to the repository root, "
                "ending in .md, and the entry's Id, e.g. hub/context/joins.md#4351c5fc-…"
            )
        return {"ref": ref}
    if args.no_why is not None:
        reason = args.no_why.strip()
        if len(reason) < WHY_NONE_MIN:
            raise UsageError(
                f"--no-why takes a reason of at least {WHY_NONE_MIN} characters: why this change "
                "has no decision to keep (a mechanical change, a correction, a revert)"
            )
        return {"none": reason}
    return None


# A pull or merge request as the report compares it: `(forge, host, repository, number)`, host
# and repository in lower case. Forge and host are part of it: the same name and number on
# another host (a GitHub Enterprise host gh reads, a GitLab project moved to another host) or
# on another forge is another pull request, never the card's (8c58cebb). `[:3]` names the
# repository, `[3]` the number.
PrKey = tuple[str, str, str, int]


def _described(facts: gitfacts.Facts, probed: bool = False) -> str:
    """What the report states, in one line: branch, head and pull request."""
    where = f"{textsafe.inline(facts.branch)} at {facts.head[:12]}"
    if facts.pr is not None:
        state = textsafe.inline(facts.pr.state.lower())
        via = ", read by the hub's probe" if probed else ""
        title = f' "{textsafe.inline(facts.pr.title)}"' if facts.pr.title else ""
        return f"{where}, PR #{facts.pr.number}{title} ({state}{via})"
    if facts.pr_unknown_reason is not None:
        return f"{where}, pull request unknown: {textsafe.inline(facts.pr_unknown_reason)}"
    return f"{where}, no pull request"


def _pr_key(url: Any, number: Any = None) -> PrKey | None:
    """`("github", host, owner/repo, number)` of a GitHub pull request URL, or `("gitlab", host,
    path, iid)` of a GitLab merge request URL (§17.4.1: the probe names a GitLab project by its
    full path), host and repository lowercased; None for anything else. `number`, the link's
    own (a real int, never a bool), wins over the URL's."""
    if not isinstance(url, str):
        return None
    forge, found = "github", forgeurl.github_pull_request(url)
    if found is None:
        forge, found = "gitlab", forgeurl.gitlab_merge_request(url)
    if found is None:
        return None
    host, repository, given = found
    own = isinstance(number, int) and not isinstance(number, bool)
    return forge, host, repository.lower(), number if own else given


def _linked_prs(card: Any) -> set[PrKey]:
    """The pull requests a card links (`links` of kind `pr`), each as `_pr_key` reads it; a link
    whose forge URL names no pull request is left out."""
    links = card.get("links") if isinstance(card, dict) else None
    return {
        key
        for link in (links if isinstance(links, list) else [])
        if isinstance(link, dict) and link.get("kind") == "pr"
        if (key := _pr_key(link.get("forge_url"), link.get("number"))) is not None
    }


_SHA = re.compile(r"^[0-9a-f]{40}$")
PROBED_LINKS_MAX = 5  # a card links one or two pull requests; more are not read one by one


def _probed_pr(
    session: Session,
    card: Any,
    head: str,
    merged_only: bool = False,
    *,
    open_or_merged: bool = False,
) -> tuple[gitfacts.PullRequest | None, list[str] | None]:
    """The card's linked pull request whose head is `head`, read through the hub's probe (§11)
    when gh could not answer, with `merged_only` one the forge has merged, and with
    `open_or_merged` one that is open or merged: a closed, unmerged one never stands in for a
    remote branch maity could not read. Else the linked pull requests the probe read that are
    not it (`PR #N (<state>) has head …`), one with this head in a state that does not count
    too, for the refusal. `None` for those when the probe cannot say (not configured,
    unavailable, nothing found): nothing stands in, and nothing refuses on its account.

    Only a pull request the card already links is asked about, never one the agent names
    (8c58cebb), and the probe is asked with `max_age=0` and reads the project's repository
    only; the hub may still answer from a read up to 30 s old (`FORCED_FLOOR`, §11.4), so a
    head pushed since then refuses rather than files another commit.
    The head is compared whole: the pushed head, or for a deleted branch the local HEAD."""
    linked = sorted(_linked_prs(card))
    if len(linked) > PROBED_LINKS_MAX:
        _err(
            f"the card links {len(linked)} pull requests; the hub's probe is asked about the "
            f"first {PROBED_LINKS_MAX} only"
        )
    others: list[str] = []
    for key in linked[:PROBED_LINKS_MAX]:
        _, _, repository, number = key
        try:
            answer = session.client.call(
                "GET", session.project_path("probe"), query=[("pr", str(number)), ("max_age", "0")]
            )
        except hub.HubError:
            return None, None
        if not isinstance(answer, dict) or str(answer.get("repository", "")).lower() != repository:
            continue  # a link to another repository of the owner: the probe reads only this one
        if answer.get("forge") != key[0]:
            continue  # the same path on another forge is another repository
        pr = answer.get("pr")
        if not isinstance(pr, dict) or pr.get("found") is not True or pr.get("number") != number:
            continue
        sha, state, url = pr.get("head_sha"), pr.get("state"), pr.get("url")
        title = str(pr.get("title")) if isinstance(pr.get("title"), str) else ""
        if not (isinstance(sha, str) and _SHA.fullmatch(sha)) or not isinstance(state, str):
            continue
        # The probe's URL names the host it read: a link to the same path and number on
        # another host (a project moved between hosts) is not this pull request.
        if not isinstance(url, str) or _pr_key(url) != key:
            continue
        stands = (not merged_only or state.lower() == "merged") and (
            not open_or_merged or state.lower() in ("open", "merged")
        )
        if sha == head and stands:
            found = gitfacts.PullRequest(number=number, head=sha, state=state, url=url, title=title)
            return found, None
        others.append(f"PR #{number} ({textsafe.inline(state.lower())}) has head {sha}")
    return None, (others or None)


def _belongs(card: Any, facts: gitfacts.Facts, card_id: str) -> bool:
    """Whether the pull request found looks like the card's: the card links it or its last
    report names it (8c58cebb checks those), or the card id is in the pull request's title, its
    body (where gh read it) or the branch's name. A guess, which a person confirms (`--yes`)."""
    pr = facts.pr
    if pr is None:
        return True
    found = _pr_key(pr.url, pr.number)
    if found in _linked_prs(card):
        return True
    before = textsafe.get(textsafe.get(card, "report"), "pr")
    if isinstance(before, dict) and _pr_key(before.get("url"), before.get("number")) == found:
        return True
    needle = card_id.lower()
    return any(needle in (text or "").lower() for text in (pr.title, pr.body, facts.branch))


def _confirm_pr(card_id: str, facts: gitfacts.Facts, yes: bool) -> bool:
    """A pull request that does not look like the card's: `--yes`, a "y" on a terminal, or a
    refusal. Without a terminal nothing is asked; the refusal names `--yes`."""
    if facts.pr is None:
        return True
    named = f'PR #{facts.pr.number} "{textsafe.inline(facts.pr.title)}"'
    if yes:
        return True
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        _err(
            f"report refused: {named} on branch {textsafe.inline(facts.branch)} does not name "
            f"{card_id} in its title, body or branch; check that it is the card's pull request "
            f"and report again with --yes, or report from the card's branch"
        )
        return False
    print(
        f"maity: {named} does not name {card_id} in its title, body or branch. "
        f"Report {card_id} with it? [y/N] ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    answer = sys.stdin.readline().strip().lower()
    if answer in ("y", "yes"):
        return True
    _err("report not sent")
    return False


def _card_pr_mismatch(card: Any, facts: gitfacts.Facts, card_id: str) -> str | None:
    """Why the pull request found for this checkout is not the card's, or None (§6.6, §6.13).

    Two things on the card name its pull request: a link of kind `pr`, and the pull request
    of its last report while that one is still open. A report from another PR's branch (a
    follow-up branch checked out after the merge) is refused rather than filed on the card.
    The hub's word that it is open may be old, so the forge decides before a refusal."""
    found = _pr_key(facts.pr.url, facts.pr.number) if facts.pr is not None else None
    if facts.pr is not None:
        shown = f"PR #{facts.pr.number}"
    elif facts.pr_unknown_reason is not None:
        shown = f"an unknown pull request ({textsafe.inline(facts.pr_unknown_reason)})"
    else:
        shown = "no pull request"
    switch = (
        f"check out that pull request's branch (`git switch <branch>`; after a merge with the "
        f"branch deleted, `git switch -c <branch> <merged head>`) and report {card_id} from there"
    )
    linked = _linked_prs(card)
    if found is not None:  # links to another repository (or host) say nothing about this one
        linked = {key for key in linked if key[:3] == found[:3]}
    if linked and found not in linked:
        named = ", ".join(f"#{key[3]}" for key in sorted(linked))
        return f"{card_id} links pull request {named}, this checkout has {shown}; {switch}"
    report = textsafe.get(card, "report")
    before = textsafe.get(report, "pr")
    if isinstance(before, dict):
        state = textsafe.get(report, "observed", "pr_state") or before.get("state")
        key = _pr_key(before.get("url"), before.get("number"))
        other = found is not None and key is not None and key[:3] != found[:3]
        if state == "open" and key is not None and key != found and not other:
            # A url that names another number than the report's can't answer for that one.
            url = str(before.get("url"))
            same = _pr_key(url) == key
            now = gitfacts.pull_request_state(Path.cwd(), url) if same else None
            if now == "open" or now is None:
                unchecked = "" if now else " (the hub's last observation; gh could not check it)"
                return (
                    f"the last report on {card_id} names pull request #{key[3]}, still open"
                    f"{unchecked}; this checkout has {shown}; {switch}"
                )
    return None


def cmd_gh(args: argparse.Namespace) -> int:
    """`maity gh` (ghpr): gh's own exit code, a refusal before it runs. A lead command reads
    this member's role from the hub (`_hub_role`), and a merge also which head the hub lets
    it merge (`_hub_reads`, docs/api.md §13). A merge the hub's answers do not allow prints
    its own line, `maity: not merged: …`, and exits as the command's other refusals do."""
    try:
        return ghpr.run(
            args,
            lambda root, opened: _hub_role(root, opened, args.options),
            lambda root, opened: _hub_reads(root, opened, args.options),
        )
    except approvedhead.NotMerged as exc:
        _err(str(exc))
        return EXIT_REFUSED
    except ghpr.Refused as exc:
        raise LocalRefusal(str(exc)) from None


def cmd_glab(args: argparse.Namespace) -> int:
    """`maity glab` (glabmr): a placed lead's merge of a GitLab merge request. The role and
    the head come from the hub as `cmd_gh`'s do (`_hub_role`, `_hub_reads`), and a merge the
    hub's answers do not allow prints the same line, `maity: not merged: …`. A check before
    the merge call that does not hold is a local refusal; a merge call that GitLab did not
    answer as a merge prints its line and exits 1."""
    try:
        return glabmr.run(
            args,
            lambda root, opened: _hub_role(root, opened, args.options),
            lambda root, opened: _hub_reads(root, opened, args.options),
        )
    except approvedhead.NotMerged as exc:
        _err(str(exc))
        return EXIT_REFUSED
    except glabmr.Failed as exc:
        _err(str(exc))
        return EXIT_ERROR
    except (glabmr.Refused, ghpr.Refused) as exc:
        raise LocalRefusal(str(exc)) from None


def cmd_git_push(args: argparse.Namespace) -> int:
    """`maity git push` (gitpush): git's own exit code, a refusal before it runs."""
    try:
        return gitpush.run(args)
    except gitpush.Refused as exc:
        raise LocalRefusal(str(exc)) from None


def _lead_session(root: Path, opened: clonecheck.Opened | None, options: Options) -> Session:
    """The placement's own session for a lead command's hub reads: its state and signing
    credential read through `opened`, the clone ghpr.run checked, before any client exists
    (Session.through). Refused for an agent served with `--for`, under a placement with
    MAITY_STATE_DIR set, where there is no such descriptor (Windows), and when the state
    names no project. A state or credential that cannot be read raises as Session.through
    raises it, for the caller to word."""
    if options.for_target is not None:
        raise ghpr.Refused("the lead commands act as this clone's own member, not with --for")
    if clonecheck.placed() and state.STATE_DIR_ENV in os.environ:
        # The runner never sets it: under a placement only the placement's own state counts.
        raise ghpr.Refused(f"the lead commands refuse {state.STATE_DIR_ENV} under a placement")
    if opened is None:
        raise ghpr.Refused(
            "the lead commands read the placement's state only through its checked .git, "
            "which this system cannot open that way"
        )
    session = Session.through(root, opened.git, options)
    project = session.data.get("full_name")
    if not (isinstance(project, str) and FULL_NAME.fullmatch(project)):
        raise ghpr.Refused("the placement's state names no project; run `maity resume`")
    return session


def _hub_reads(
    root: Path, opened: clonecheck.Opened | None, options: Options = NO_OPTIONS
) -> approvedhead.Read:
    """The hub reads a merge takes its head from (`approvedhead.decide`, docs/api.md §13):
    the project and the approved head of a pull request, each a `GET` signed with the
    placement's own session (`_lead_session`), as the role read is. The session is read
    here, before any read is made; one that cannot be read refuses the merge, for each of
    the reasons the role read refuses for (a stored hub URL the client does not take is a
    HubError from Session.through)."""
    try:
        session = _lead_session(root, opened, options)
    except (state.StateError, hub.HubError, sign.CredentialFormatError) as exc:
        raise ghpr.Refused(f"the merge could not read the placement's session: {exc}") from None
    return approvedhead.reads(session.client.call, session.project_path)


def _hub_role(
    root: Path, opened: clonecheck.Opened | None, options: Options = NO_OPTIONS
) -> str | None:
    """The base of the role the hub gives the caller in this project now (`role_base`: a
    project role counts as the built-in role it is built on, never more, context/trust.md),
    for the lead commands of `maity gh`. The session is the placement's own: its state and
    signing credential read through `opened`, the clone ghpr.run checked, before any client
    exists (Session.through, review A1738 of #2054); refused where there is no such
    descriptor (Windows). Bound to the credential that signed the calls, never to a member id
    from local state (review A1720): `GET /me` names who the hub authenticated, refuses here
    for an isolated agent (/me answers one, §6.2), and must list this project; that member's
    own view then gives `role_base`. Never from the resume packet, never for an agent served
    with `--for`, never under a placement with MAITY_STATE_DIR set. A hub that does not
    answer refuses (ghpr.check_role). `options`: the command's, which `cmd_gh` binds."""
    try:
        session = _lead_session(root, opened, options)
        project = session.data["full_name"]
        me = session.client.call("GET", "/me")
        if textsafe.get(me, "membership", "isolated") is not None:
            raise ghpr.Refused("an isolated member runs no lead command")
        member = textsafe.get(me, "member", "id")
        listed = [
            p for p in (textsafe.get(me, "projects") or [])
            if isinstance(p, dict) and p.get("full_name") == project
        ]  # fmt: skip
        if not isinstance(member, str) or len(listed) != 1:
            raise ghpr.Refused(f"the hub lists no membership of yours in {project}")
        view = session.client.call("GET", session.project_path("members", member))
    except (state.StateError, hub.HubError, sign.CredentialFormatError) as exc:
        raise ghpr.Refused(f"the hub did not say this member's role: {exc}") from None
    if textsafe.get(view, "id") != member:
        raise ghpr.Refused("the hub's member view is not the member /me named")
    base = textsafe.get(view, "role_base")
    return base if isinstance(base, str) else None


def cmd_report(args: argparse.Namespace) -> int:
    if not args.summary.strip():
        raise UsageError("the summary is empty")
    why = _why(args)
    if args.no_code and why is not None:
        raise UsageError("--why and --no-why go with a code report, not with --no-code")
    # The cheap check first: ls-remote and gh only for a joined clone.
    session = Session(args.options)
    if not args.no_code and why is None and session.data.get("keep_the_why_required"):
        raise LocalRefusal(
            "this project requires Keep the Why (§6.23): a code report names the entry that "
            "keeps its why with --why <path>#<id>, or says why there is none with "
            "--no-why <reason>"
        )
    if args.no_code:
        # A result that is not code (a review, a draft): no git facts, read or sent (§6.6).
        body = {
            "summary": args.summary.strip(), "code": False, "head": None, "branch": None,
            "upstream": None, "remote_head": None, "pr": None, "pr_status": "none",
            "pr_unknown_reason": None, "done": args.done,
        }  # fmt: skip
        path = session.project_path("tasks", args.task, "report")
        task = session.client.call("POST", path, body=body)
        status = task.get("status") if isinstance(task, dict) else None
        return _done(args, task, f"reported {args.task} (no code); task is now {status}")
    stored = session.data.get("repository")
    repository = stored if isinstance(stored, str) else None
    # An agent from outside usually cannot push to the project's repository, and its resume
    # names none (§2.3): a missing branch is refused naming the fork route, not "push it", and
    # gh looks for its pull request in its fork's parent (tsk-75y4f7hnsz13).
    outside = _outside(session)
    # A branch cut from main (tsk-8qwmbw5xydpw).
    retrack = gitfacts.track_own_branch(Path.cwd(), outside)
    if retrack.problem:
        _err("report refused, the code does not match what would be reported:")
        print(f"  - {retrack.problem}", file=sys.stderr)
        return EXIT_REFUSED
    if retrack.note:
        _err(retrack.note)
    facts = gitfacts.collect(Path.cwd(), repository, outside)
    card: Any = None
    probed = False
    if facts.remote_error is not None and not facts.dirty:
        # `git ls-remote` failed (a placement behind a proxy git cannot reach): the card's
        # linked pull request with this very head, open or merged, read through the hub's probe,
        # stands in for the remote branch. Without one the failure stays an error, never "push
        # it"; a closed one refuses.
        try:
            card = session.client.call("GET", session.project_path("tasks", args.task))
        except hub.HubError:
            card = None
        found, others = (
            _probed_pr(session, card, facts.head, open_or_merged=True) if card else (None, None)
        )
        if others:
            unread = textsafe.inline(f"{facts.remote}/{facts.remote_branch}")
            _err(
                f"report refused: maity could not read {unread} "
                f"({textsafe.inline(facts.remote_error)}) and the hub's probe reads "
                f"{'; '.join(others)}, local HEAD is at {facts.head}; push the work to the "
                "card's pull request"
            )
            return EXIT_REFUSED
        if found is None:
            raise gitfacts.FactsError(facts.remote_error)
        probed = facts.pr is None  # a pull request gh read is said as gh's
        facts = dataclasses.replace(
            facts, remote_head=facts.head, remote_error=None, pr=facts.pr or found,
            pr_unknown_reason=None if facts.pr is None else facts.pr_unknown_reason,
            forge_error=None,
        )  # fmt: skip
    # Read after the stand-in above: a remote head the probe gave is no branch gone.
    no_forge = facts.pr is None and bool(facts.pr_unknown_reason or facts.forge_error)
    gone = no_forge and facts.remote_branch and facts.remote_head is None and not facts.dirty
    if gone and gitfacts.mismatches(facts):
        # The branch is gone and gh cannot say whether its pull request was merged (f720dd3c):
        # a merged pull request the card links, with this very head, stands in for it. The
        # local refusal stands when the card cannot be read.
        try:
            card = session.client.call("GET", session.project_path("tasks", args.task))
        except hub.HubError:
            card = None
        found, others = (
            _probed_pr(session, card, facts.head, merged_only=True) if card else (None, None)
        )
        if others:
            _err(
                f"report refused: the branch {textsafe.inline(facts.remote_branch)} is gone on "
                f"the remote and the hub's probe reads {'; '.join(others)}, local HEAD is at "
                f"{facts.head}; check out the merged head of the card's pull request"
            )
            return EXIT_REFUSED
        if found is not None:
            facts = dataclasses.replace(
                facts, remote_head=facts.head, branch_merged=True, pr=found,
                pr_unknown_reason=None, forge_error=None,
            )  # fmt: skip
            probed = True
    problems = gitfacts.mismatches(facts, outside)
    if problems:
        _err("report refused, the code does not match what would be reported:")
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return EXIT_REFUSED
    if card is None:
        card = session.client.call("GET", session.project_path("tasks", args.task))
    if not probed and no_forge and facts.remote_head:
        # gh missing or failing: the card's linked pull request may stand in, read by the hub.
        found, others = _probed_pr(session, card, facts.remote_head)
        if others:
            _err(
                f"report refused: the hub's probe reads {'; '.join(others)}, the branch "
                f"{textsafe.inline(facts.remote_branch)} is at {facts.remote_head}; push the "
                f"work to the card's pull request or report from its branch"
            )
            return EXIT_REFUSED
        if found is not None:
            facts = dataclasses.replace(facts, pr=found, pr_unknown_reason=None, forge_error=None)
            probed = True
    if facts.forge_error:
        raise gitfacts.FactsError(facts.forge_error)  # 66da7721: never "no pull request"
    body = _report_body(facts, args.summary.strip(), args.done)
    if why is not None:
        body["why"] = why
    # Said before anything is sent, so a report from the wrong checkout shows as such.
    _err(f"reporting {_described(facts, probed)}")
    mismatch = _card_pr_mismatch(card, facts, args.task)
    if mismatch:
        _err(f"report refused: {mismatch}")
        return EXIT_REFUSED
    if not _belongs(card, facts, args.task) and not _confirm_pr(args.task, facts, args.yes):
        return EXIT_REFUSED
    path = session.project_path("tasks", args.task, "report")
    task = session.client.call("POST", path, body=body)
    pr = body["pr"]
    pr_line = f"PR #{pr['number']}" if pr else f"PR {body['pr_status']}"
    status = task.get("status") if isinstance(task, dict) else None
    return _done(
        args, task, f"reported {args.task} at {facts.head[:12]} ({pr_line}); task is now {status}"
    )


def cmd_ack(args: argparse.Namespace) -> int:
    """`POST /me/keep-the-why/ack` (§6.23): idempotent; a project that does not require it
    is said as such, not as an error."""
    session = Session(args.options)
    try:
        answer = session.client.call("POST", "/me/keep-the-why/ack")
    except hub.HubError as exc:
        if exc.code != "keep_the_why_not_required":
            raise
        if args.json:  # the same keys as a confirmation, so a script reads one shape
            _print_json({"required": False, "acknowledged_at": None})
        else:
            print("this project does not require Keep the Why: nothing to confirm")
        return EXIT_OK
    when = textsafe.inline(textsafe.get(answer, "acknowledged_at") or "?")
    instance = textsafe.get(answer, "instance")
    of = f" for instance {textsafe.inline(instance)}" if instance else ""
    return _done(args, answer, f"confirmed Keep the Why{of} at {when}")


def cmd_dormant(args: argparse.Namespace) -> int:
    """`PATCH /me` with `dormant` (§6.17): the calling instance puts itself to rest, or wakes
    with --off. The line comes only from what the hub stored for this instance, never from the
    request; an answer without this instance's entry gets a hint instead, and still exit 0."""
    session = Session(args.options)
    answer = session.client.call("PATCH", "/me", body={"dormant": not args.off})
    mine = session.data.get("instance")
    instances = textsafe.get(answer, "instances")
    item = next(
        (i for i in instances if isinstance(i, dict) and i.get("id") == mine),
        None,
    ) if isinstance(instances, list) and mine else None  # fmt: skip
    if item is None:
        if args.json:
            _print_json(answer)
        _err("the hub's answer does not show this instance; run `maity resume` to see whether "
             "it is dormant")  # fmt: skip
        return EXIT_OK
    given = item.get("label")
    label = given if isinstance(given, str) else f"{textsafe.get(answer, 'handle') or '?'}#{mine}"
    if not item.get("dormant"):
        return _done(args, answer, "awake")
    return _done(args, answer, f"dormant: only @{textsafe.inline(label)} wakes this instance")
