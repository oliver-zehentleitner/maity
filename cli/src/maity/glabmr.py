"""`maity glab`: a placed lead's merge of a GitLab merge request, on its own clone's project,
nothing else (tsk-4tsssng2mzkt; docs/design/gitlab-agent-side.md, Q1 (A) and Q3 (A)).

maity's own command, not GitLab's `glab` CLI, which no placed session runs. Like `maity gh`
(ghpr) it runs outside the harness's sandbox, takes only the shape below, and works on the
project the runner recorded for the clone, never one the command line or the environment
names. Unlike `maity gh` it starts no program: it calls GitLab's API itself (gitlabapi), with a
token read at each call from the source the runner's `forge_token` record names (forgetoken).

    maity glab mr merge <iid> [--match-head-commit <sha>] --subject <text>
                              (--body <text> | --body-file <file>)

What a merge passes, in this order, and nothing is merged unless all of it holds:

1. The runner's records: `pull_requests` with the first line `gitlab` (a GitHub record is
   refused, naming `maity gh pr merge`), then the lead record, read as `maity gh`'s lead
   commands read it (`ghpr.lead_granted`): only from this placement's own directory of the
   runner's. A lead joined by hand, without a runner, has no such records and is refused.
2. The hub's role for this member at this call, `manager` by its base (`ghpr.check_role`).
3. The command's own checks: the iid, the sha when one is given, the subject, the body with
   its footer lines left out (`ghpr.lead_body`).
4. The token source the runner recorded (`forgetoken.source`): refused before any call when
   there is none or it is not one this maity reads.
5. Which head is merged (`approvedhead.decide`, docs/api.md §13's seven cases, the one table
   every forge's merge command uses): the sha the lead named while the project asks for no
   approved head, where `--match-head-commit` is required; the hub's approved head once it
   asks for one, and then no other. The merge request is shown as `!<iid>`.
6. The token, read now (`forgetoken.read`).
7. GitLab's own state, two reads: the project (still at the recorded path, fast-forward merges,
   squashing allowed, no merge train) and the merge request (this project's, open, no draft,
   its head exactly the head of step 5, `mergeable`).
8. The merge call: a squash of exactly that head, sent as the call's `sha` in every case, so
   GitLab itself refuses once the source branch has moved. No parameter that merges later, no
   rebase call, nothing about the source branch.

Every string GitLab gives is shown cleaned (`textsafe`) or not at all; a refusal of the
credential (401, 403) is said in maity's words without GitLab's text.

The token is in no output, however GitLab's answer spells it. Three places hold that, each for
what the one before cannot see: gitlabapi takes the token out of the answer's bytes and, after
JSON's decoding, out of every string `Reply.object` gives; and `run` looks at each message of
its own once more before it is raised (`_tokenless`), since cleaning a value for the terminal
writes a control character as visible text, which can spell a token that the decoded value
did not hold. A squash commit's id is printed only when the answer, read that way, names a
full commit id; otherwise the merge is reported without one and a line on stderr says so.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

from maity import approvedhead, clonecheck, forgetoken, ghpr, gitlabapi, repourl, textsafe

ALLOWED = (
    "for a placed lead (a manager, with lead = true in the grant) on a GitLab project: "
    "maity glab mr merge <iid> [--match-head-commit <sha>] --subject <text> (--body <text> |"
    " --body-file <file>) (--match-head-commit is required unless the project asks for an"
    " approved head, policy.head_approvals above 0: then the hub's approved head is merged;"
    " the head merged is always sent to GitLab as the merge's sha)"
)
COMMAND_TIMEOUT = 60.0  # seconds for all of GitLab's part of one merge
SHOWN_MAX = 64  # characters of a value of GitLab's that a refusal shows


class Refused(Exception):
    """The call is not one `maity glab` makes, or a check before the merge call did not
    hold; nothing was merged. The text says why."""


class Failed(Exception):
    """The merge call was sent and did not end as a merge maity can confirm."""


def parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    """The `glab` command's own parser, strict as `maity gh`'s: no abbreviations and only
    these options, so another method, an auto-merge or another project is refused by argparse
    before anything runs."""
    glab: argparse.ArgumentParser = sub.add_parser(
        "glab",
        help="merge a merge request of this clone's GitLab project (a placed lead)",
        description="Merge requests on this clone's GitLab project only, under a runner "
        "placement. maity's own command: it calls GitLab's API itself and runs no glab. " + ALLOWED,
        allow_abbrev=False,
    )
    glab_sub = glab.add_subparsers(dest="glab_group", required=True)
    mr = glab_sub.add_parser("mr", help="merge requests", allow_abbrev=False)
    mr_sub = mr.add_subparsers(dest="glab_command", required=True)
    merge = mr_sub.add_parser(
        "merge",
        help="squash-merge a merge request (a placed lead: a manager, with lead = true in the"
        " grant)",
        allow_abbrev=False,
    )
    merge.add_argument("iid", help="the merge request's iid, the number in !<iid>")
    merge.add_argument(
        "--match-head-commit",
        dest="head_commit",
        help="the full sha of the head you read; GitLab refuses if it moved. Required unless "
        "the project asks for an approved head (policy.head_approvals above 0): then the hub's "
        "approved head is merged, and a sha given here must be that one",
    )
    merge.add_argument("--subject", required=True, help="the squash commit's subject, one line")
    body = merge.add_mutually_exclusive_group(required=True)
    body.add_argument("--body", help="the body as text")
    body.add_argument("--body-file", help="a file in this clone or the scratch, read by maity")
    return glab


def project(root: Path, dot_git: int | None = None) -> tuple[str, str]:
    """The host and the project's path the runner recorded for the clone at `root`, from its
    `pull_requests` record of kind `gitlab` (`ghpr.record_kind`); Refused when the grant has
    no pull requests, the record is GitHub's, or it is not one the runner writes."""
    name = ghpr.PULL_REQUESTS
    try:
        data = clonecheck.runner_record(root, dot_git, name, ghpr.RECORD_MAX)
        lines = data.decode("utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    except (OSError, UnicodeDecodeError, clonecheck.Refused):
        raise Refused(f"the runner's record {name} is not readable") from None
    if not lines:
        raise Refused(
            "this clone's repository grants no merge requests: the runner's operator sets "
            "pull_requests = true in its repositories table"
        )
    kind, rest = ghpr.record_kind(lines)
    if kind != ghpr.GITLAB:
        if len(rest) == 2 and repourl.recorded(rest[0]):
            raise Refused(
                f"maity glab works on GitLab only; the runner records this clone's repository"
                f" ({rest[0]}) as {kind} (its {name} record): merge its pull request with"
                " maity gh pr merge"
            )
        raise Refused(f"the runner's record {name} is not one it writes")
    if not repourl.recorded(rest[0]):
        raise Refused(f"the runner's record {name} is not one it writes")
    host, _, path = rest[0].partition("/")
    return host, path


def checked(
    args: argparse.Namespace, root: Path, opened: clonecheck.Opened | None
) -> tuple[int, str]:
    """The command's own checks, as `maity gh pr merge` makes them and in its order: the iid,
    the sha when one is given, the subject, the body. Returns the iid and the squash commit's
    message: the subject, then, when the body is not empty, an empty line and the body without
    its footer lines."""
    if not ghpr.NUMBER.fullmatch(args.iid):
        raise Refused(f"{args.iid!r}: a merge names the merge request by its iid")
    if args.head_commit is not None and not ghpr.SHA.fullmatch(args.head_commit):
        raise Refused(
            f"--match-head-commit {args.head_commit!r}: the head's full sha, "
            "40 lowercase hex characters"
        )
    if not args.subject.strip() or not args.subject.isprintable():
        raise Refused("--subject: one line of text")
    body = ghpr.lead_body(args, root, opened).strip("\r\n")
    message = f"{args.subject}\n\n{body}" if body.strip() else args.subject
    return int(args.iid), message


def _shown(value: object) -> str:
    """A value of GitLab's for a refusal: a short string cleaned onto its line, else a word
    for what it is not."""
    if isinstance(value, str) and value:
        cut = value if len(value) <= SHOWN_MAX else value[:SHOWN_MAX] + "…"
        return textsafe.inline(cut)
    return "nothing maity reads" if value is None else "a value maity does not read"


def _answer(reply: gitlabapi.Reply, what: str) -> dict[str, Any]:
    """A read's answer as a JSON object; Refused, in maity's words and without GitLab's text,
    for a status other than 2xx or a body that is none."""
    if reply.status in (401, 403):
        raise Refused(
            f"the forge refused the credential (HTTP {reply.status}) for {what}; nothing merged"
        )
    if reply.status == 404:
        raise Refused(
            f"GitLab knows no {what}, or the token may not see it (HTTP 404); nothing merged"
        )
    if not 200 <= reply.status < 300:
        raise Refused(f"GitLab answered HTTP {reply.status} for {what}; nothing merged")
    answer = reply.object()
    if answer is None:
        raise Refused(f"GitLab's answer for {what} is no JSON object; nothing merged")
    return answer


def _id(value: object) -> bool:
    """A JSON integer from 1 up, never a boolean: an id of GitLab's."""
    return type(value) is int and value >= 1


def check_project(answer: dict[str, Any], repository: str, path: str) -> int:
    """The project's id, when its answer allows the merge maity makes; Refused otherwise,
    before any merge call. The project must still be at the recorded path (GitLab answers a
    moved project under its old path too), merge by fast-forward (the one method that leaves
    exactly the squash commit on the target), allow squashing, and have no merge train, which
    would take the moment and the method of the merge. Only the train field may be missing
    (absent or null, as on the free feature set); every other field refuses when it is. The
    train field passes as absent, null or the boolean false and nothing else: a 0, an empty
    string or any other value refuses."""
    named = answer.get(gitlabapi.PROJECT_PATH)
    if not isinstance(named, str) or not named.isascii() or named.lower() != path.lower():
        raise Refused(
            f"GitLab answers for {_shown(named)}, not for {repository} (the project moved, or"
            " GitLab could not say); nothing merged"
        )
    project_id = answer.get(gitlabapi.PROJECT_ID)
    if not isinstance(project_id, int) or not _id(project_id):
        raise Refused(f"GitLab's answer for {repository} names no project id; nothing merged")
    method = answer.get(gitlabapi.MERGE_METHOD)
    if method != gitlabapi.MERGE_METHOD_FF:
        raise Refused(
            f"{repository} merges by {_shown(method)}, not by fast-forward"
            f" ({gitlabapi.MERGE_METHOD} = {gitlabapi.MERGE_METHOD_FF}): maity glab merges only"
            " where the squash commit alone lands on the target; nothing merged"
        )
    squash = answer.get(gitlabapi.SQUASH_OPTION)
    if not isinstance(squash, str) or squash not in gitlabapi.SQUASH_ALLOWED:
        raise Refused(
            f"{repository} does not allow squashing ({gitlabapi.SQUASH_OPTION} is"
            f" {_shown(squash)}; maity glab takes {', '.join(gitlabapi.SQUASH_ALLOWED)});"
            " nothing merged"
        )
    trains = answer.get(gitlabapi.MERGE_TRAINS)
    # By identity: `0 == False` in Python, so a comparison would take a JSON 0 or 0.0 for false.
    if trains is not None and trains is not False:
        raise Refused(
            f"{repository} merges through a merge train (or GitLab could not say): maity glab"
            " merges only by a direct squash of the head named; nothing merged"
        )
    return project_id


# The merge states that get a message of their own (the design's test-bed notes).
NOT_MERGEABLE = {
    gitlabapi.STATUS_NEED_REBASE: (
        "the target branch has moved (need_rebase): the author brings the branch up to date"
        " (merges or rebases the target, and pushes), and the new head is reviewed again;"
        " maity never rebases on the server"
    ),
    gitlabapi.STATUS_CI: "its pipeline has not succeeded (ci_must_pass)",
    gitlabapi.STATUS_DISCUSSIONS: "it has unresolved discussions (discussions_not_resolved)",
}


def check_merge_request(answer: dict[str, Any], iid: int, project_id: int, head: str) -> None:
    """Refused unless the merge request's answer is the one asked for and allows the merge of
    `head` now: its iid, this project as its own and as its target, open, no draft, its head
    exactly `head`, and GitLab's own word that it is mergeable. A field that is missing or of
    another type refuses (fail closed)."""
    shown = f"!{iid}"
    if answer.get(gitlabapi.MR_IID) != iid or type(answer.get(gitlabapi.MR_IID)) is not int:
        raise Refused(f"GitLab answered for another merge request than {shown}; nothing merged")
    for key in (gitlabapi.MR_PROJECT, gitlabapi.MR_TARGET_PROJECT):
        if not _id(answer.get(key)) or answer.get(key) != project_id:
            raise Refused(
                f"{shown} is not a merge request into this project (or GitLab could not say);"
                " nothing merged"
            )
    state = answer.get(gitlabapi.MR_STATE)
    if state != gitlabapi.MR_OPENED:
        raise Refused(f"{shown} is not open (its state is {_shown(state)}); nothing merged")
    if answer.get(gitlabapi.MR_DRAFT) is not False:
        raise Refused(f"{shown} is a draft (or GitLab could not say); nothing merged")
    if answer.get(gitlabapi.MR_SHA) != head:
        raise Refused(
            f"{shown}'s head is not {head} (it moved, or GitLab could not say): read it again"
            " before merging; nothing merged"
        )
    status = answer.get(gitlabapi.MR_STATUS)
    if status != gitlabapi.STATUS_MERGEABLE:
        why = NOT_MERGEABLE.get(status) if isinstance(status, str) else None
        if why is None:
            why = f"GitLab's merge status is {_shown(status)}"
        raise Refused(f"{shown} cannot be merged now: {why}; nothing merged")


NO_COMMIT_ID = (
    "maity: the merge is made, but GitLab's answer names no squash commit id maity can show"
    " (none, or not a full commit id): read the merge request for the commit\n"
)


def merged_line(reply: gitlabapi.Reply, iid: int, head: str) -> tuple[str, str]:
    """The lines for a merge call GitLab answered, for stdout and for stderr: `merged !<iid>
    at <head> as <squash commit>` and nothing when the answer says the merge request is merged
    and names the commit; `merged !<iid> at <head>` and NO_COMMIT_ID when it says merged and
    names no full commit id (the merge is made either way); Failed otherwise, in maity's
    words. Nothing of GitLab's answer is printed but a squash commit's id that is one."""
    shown = f"!{iid}"
    if reply.status in (401, 403):
        raise Failed(
            f"the forge refused the credential (HTTP {reply.status}) for the merge of {shown};"
            " nothing merged"
        )
    if reply.status == gitlabapi.STATUS_STALE_SHA:
        raise Failed(
            f"GitLab refused the merge of {shown} (HTTP {reply.status}): its head is no longer"
            f" {head}, or it changed meanwhile; read it again before merging; nothing merged"
        )
    if reply.status in gitlabapi.STATUS_NOT_MERGEABLE:
        raise Failed(
            f"GitLab refused the merge of {shown} (HTTP {reply.status}): it cannot be merged"
            " now, or this token may not merge into the target branch; nothing merged"
        )
    if not 200 <= reply.status < 300:
        raise Failed(
            f"GitLab answered HTTP {reply.status} for the merge of {shown}: read the merge"
            " request before trying again"
        )
    answer = reply.object()
    if answer is None or answer.get(gitlabapi.MR_STATE) != gitlabapi.MR_MERGED:
        raise Failed(
            f"GitLab took the merge call for {shown} (HTTP {reply.status}) without saying it is"
            " merged, so it may have taken effect: read the merge request"
        )
    commit = answer.get(gitlabapi.MR_SQUASH_COMMIT)
    if isinstance(commit, str) and ghpr.HEAD_OID.fullmatch(commit) is not None:
        return f"merged {shown} at {head} as {commit}\n", ""
    return f"merged {shown} at {head}\n", NO_COMMIT_ID


def _tokenless(text: str, token: forgetoken.Token, instead: str) -> str:
    """A message of this command's as it may be shown: `text` when it holds no token, with
    the fixed word where the token stood when it does, and `instead` (fixed words of maity's
    own, nothing of GitLab's) when even that would hold the token again."""
    if not token.within(text):
        return text
    shown = token.blanked(text)
    return instead if token.within(shown) else shown


def run(
    args: argparse.Namespace,
    role_of: ghpr.RoleOf | None = None,
    reads_of: ghpr.ReadsOf | None = None,
    opener: gitlabapi.Opener | None = None,
) -> int:
    """The merge, under the runner's placement only: 0 when GitLab says the merge request is
    merged. The steps and their order are the module's (above). Refused for everything that
    stops before the merge call, approvedhead.NotMerged when the hub's answers merge nothing,
    Failed for a merge call that did not end as a merge. `opener` sends the calls to GitLab
    (`gitlabapi.urllib_opener` when left out)."""
    try:
        root = clonecheck.placement_root()
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    if root is None:
        raise Refused("maity glab runs only in a session a runner placed; " + ALLOWED)
    try:
        with clonecheck.opened_clone(root) as opened:
            dot_git = None if opened is None else opened.git
            host, path = project(root, dot_git)
            ghpr.lead_granted(root, dot_git)
            ghpr.check_role(role_of, root, opened)
            iid, message = checked(args, root, opened)
            named = forgetoken.source(root, dot_git)
            if named.kind != forgetoken.FILE:
                forgetoken.read(named)  # refuses, in words, a source this maity does not read
            if reads_of is None:
                raise Refused("the merge needs the project's policy from the hub")
            decision = approvedhead.decide(
                reads_of(root, opened), iid, args.head_commit, shown=f"!{iid}"
            )
            head = decision.pinned()
            if not ghpr.SHA.fullmatch(head):  # never anything but a full commit id as `sha`
                raise Refused("the head to merge is no full commit id; nothing merged")
    except (clonecheck.Refused, ghpr.Refused, forgetoken.Refused) as exc:
        raise Refused(str(exc)) from None
    repository = f"{host}/{path}"
    try:
        token = forgetoken.read(named)
    except forgetoken.Refused as exc:
        raise Refused(str(exc)) from None
    client = gitlabapi.GitLab(host, path, token, time.monotonic() + COMMAND_TIMEOUT, opener)
    # From here on a message can carry text of GitLab's. Each is looked at once more as a
    # whole, as it would be printed, before it leaves this function.
    try:
        out, note = _merge(client, repository, path, iid, head, message)
    except Refused as exc:
        said = _tokenless(
            str(exc), token, "GitLab's answer is not one maity can show; nothing merged"
        )
        raise Refused(said) from None
    except Failed as exc:
        said = _tokenless(
            str(exc),
            token,
            f"the merge call for !{iid} did not end as a merge maity can confirm, and GitLab's"
            " answer is not one maity can show: read the merge request",
        )
        raise Failed(said) from None
    # `out` is maity's own words, the iid, the head the hub or the lead named, and a commit id
    # that matched as one in an answer already without the token: nothing of GitLab's else.
    sys.stdout.write(out)
    sys.stdout.flush()
    if note:
        sys.stderr.write(note)
        sys.stderr.flush()
    return 0


def _merge(
    client: gitlabapi.GitLab, repository: str, path: str, iid: int, head: str, message: str
) -> tuple[str, str]:
    """GitLab's part of the merge: the two reads and their checks (Refused), then the one
    merge call (Failed); what `merged_line` gives for it."""
    try:
        project_id = check_project(_answer(client.project(), repository), repository, path)
        check_merge_request(
            _answer(client.merge_request(iid), f"!{iid} of {repository}"), iid, project_id, head
        )
    except gitlabapi.Unreached as exc:
        raise Refused(f"{exc}; nothing merged") from None
    try:
        reply = client.merge(iid, head, message)
    except gitlabapi.Unreached as exc:
        raise Failed(
            f"{exc}: the merge call for !{iid} got no answer, so it may have taken effect;"
            " read the merge request"
        ) from None
    return merged_line(reply, iid, head)
