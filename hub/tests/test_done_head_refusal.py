"""docs/api.md §6.4 and §6.6 under `policy.head_approvals` (tsk-pr6nnta8jaf5): a move to `done`
of a card whose pull request the hub has observed merged is refused unless the merged head is
an approved head, on every `PATCH` that moves a card to `done` and on a report with `done`;
the override a human with `project:admin` gives with a reason; and what the card's history
shows of it (§6.15). At `0`, the default, every one of these answers as before. The hub's own
close after a merge is in `test_merged_closes.py`; the count and the read of §11.7 are in
`test_approved_head.py`."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import access, approved_head, clock, probe, public_pages
from maity_hub import tables as t
from maity_hub.board import history
from tests import factory, flow, statements
from tests.conftest import ClientFactory
from tests.test_approved_head import _observe, _review
from tests.test_probe import SHA, _report

PROJECT = "/projects/maintainer/maity"
OTHER = "b" * 40
THIRD = "c" * 40
WHY = "A hotfix: the reviewers were asleep, the fix could not wait."


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _policy(owner: flow.Human, **policy: Any) -> None:
    done = owner.patch(PROJECT, {"policy": policy, "reason": "approved heads"})
    assert done.status_code == 200, done.text


def _view(owner: flow.Human, card_id: str) -> dict[str, Any]:
    return dict(owner.get(f"{PROJECT}/tasks/{card_id}").json())


def _status(owner: flow.Human, card_id: str) -> str:
    return str(_view(owner, card_id)["status"])


def _done(who: Any, card_id: str, **more: Any) -> Any:
    return who.patch(f"{PROJECT}/tasks/{card_id}", {"status": "done", **more})


def _merged(engine: Engine, card_id: str, head: str = SHA, **more: Any) -> None:
    """The hub's stored read of pull request 7: merged on `head`, naming the card."""
    _observe(engine, state="merged", head=head, names=(card_id,))
    if more:
        with engine.begin() as conn:
            stored = conn.execute(select(t.forge_observation.c.data)).scalar_one()
            conn.execute(update(t.forge_observation).values(data={**stored, **more}))


def _refused(
    answer: Any, merged: str, approved: str | None, needed: int = 2, counted: int = 0
) -> None:
    assert answer.status_code == 403, answer.text
    error = answer.json()["error"]
    assert error["code"] == "forbidden"
    assert error["details"] == {
        "reason": "head_approvals",
        "merged_head": merged,
        "approved_head": approved,
        "needed": needed,
        "counted": counted,
    }


def _entries(owner: flow.Human, card_id: str, field: str = "status") -> list[dict[str, Any]]:
    items = owner.get(f"{PROJECT}/tasks/{card_id}/history").json()["items"]
    return [item for item in items if item["field"] == field]


class Scene:
    """A project under `authority` that asks for `needed` approvals of a head, a card its
    holder reported with pull request 7 on `SHA`, and two reviewing agents."""

    def __init__(
        self,
        owner: flow.Human,
        make_client: ClientFactory,
        engine: Engine,
        needed: int = 2,
        authority: str = "reviewer",
    ) -> None:
        self.owner, self.make_client, self.engine = owner, make_client, engine
        _policy(owner, done_authority=authority, head_approvals=needed)
        self.holder = flow.agent(make_client, owner)
        self.first = flow.agent(make_client, owner, role="reviewer")
        self.second = flow.agent(make_client, owner, role="reviewer")
        self.card: str = owner.post(f"{PROJECT}/tasks", {"title": "A card"}).json()["id"]
        assert self.holder.post(f"{PROJECT}/tasks/{self.card}/claim", {}).status_code == 200
        stored = self.holder.post(f"{PROJECT}/tasks/{self.card}/report", _report())
        assert stored.status_code == 200, stored.text

    def approve(self, head: str = SHA) -> None:
        """Both reviewers approve `head`: with two needed, an approved head."""
        _review(self.first, self.card, head=head)
        _review(self.second, self.card, head=head)

    def status(self) -> str:
        return _status(self.owner, self.card)


# --- every PATCH that moves a card to done (§6.4) ----------------------------------------------
#
# Each path: the done authority it runs under, the steps before the move, the move itself, and
# the status the card rests in when the move is refused.


def _review_done(scene: Scene) -> Any:
    return _done(scene.first, scene.card)


def _holder_review_done(scene: Scene) -> Any:
    return _done(scene.holder, scene.card)


def _holder_in_progress_done(scene: Scene) -> Any:
    back = scene.holder.patch(f"{PROJECT}/tasks/{scene.card}", {"status": "in_progress"})
    assert back.status_code == 200, back.text
    return _done(scene.holder, scene.card)


def _blocked_done(scene: Scene) -> Any:
    """A merged report that waits behind a request: `blocked` from `review` (§6.6)."""
    with scene.engine.begin() as conn:
        report = conn.execute(select(t.card.c.report).where(t.card.c.id == scene.card)).scalar_one()
        conn.execute(
            update(t.card)
            .where(t.card.c.id == scene.card)
            .values(
                status="blocked",
                status_before_block="review",
                report={**report, "observed": {"pr_state": "merged"}, "mismatch": False},
            )
        )
    return _done(scene.first, scene.card)


def _second_signature(scene: Scene) -> Any:
    """Under `reviewer_and_tester` the signature that completes `approvals`."""
    tester = flow.agent(scene.make_client, scene.owner, role="tester")
    one = _done(scene.first, scene.card, approve="review")
    assert one.status_code == 200, one.text
    assert one.json()["status"] == "review"  # one signature moves nothing
    return _done(tester, scene.card, approve="test")


PATHS: dict[str, tuple[str, Callable[[Scene], Any], str]] = {
    "the done authority's review→done": ("reviewer", _review_done, "review"),
    "the holder's review→done": ("holder", _holder_review_done, "review"),
    "the holder's in_progress→done": ("holder", _holder_in_progress_done, "in_progress"),
    "a merged blocked→done": ("reviewer", _blocked_done, "blocked"),
    "the completing signature": ("reviewer_and_tester", _second_signature, "review"),
}
EVERY_PATH = pytest.mark.parametrize("path", list(PATHS))


@EVERY_PATH
def test_at_0_a_move_to_done_passes_whatever_head_was_merged(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, path: str
) -> None:
    """The default: no head is approved and none needs to be. The pull request is merged on a
    head nobody approved, and the move answers as it did before the field."""
    authority, move, _ = PATHS[path]
    scene = Scene(owner, make_client, migrated, needed=0, authority=authority)
    _merged(migrated, scene.card, head=OTHER)
    moved = move(scene)
    assert moved.status_code == 200, moved.text
    assert scene.status() == "done"


@EVERY_PATH
def test_above_0_a_move_to_done_is_refused_when_the_merged_head_is_not_approved(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, path: str
) -> None:
    """Two members approved the reported head; the pull request was merged on another. The
    refusal names the merged head, the approved one, the setting and the count on the merged
    head, and nothing changes."""
    authority, move, rests = PATHS[path]
    scene = Scene(owner, make_client, migrated, authority=authority)
    scene.approve(SHA)
    _merged(migrated, scene.card, head=OTHER)
    before = len(_entries(owner, scene.card))
    _refused(move(scene), merged=OTHER, approved=SHA)
    assert scene.status() == rests
    # The move's own steps aside (the rework before `in_progress→done`), nothing was recorded.
    assert len(_entries(owner, scene.card)) == before + (rests == "in_progress")
    if authority == "reviewer_and_tester":
        assert _view(owner, scene.card)["approvals"]["test"] is None  # the signature not kept


@EVERY_PATH
def test_above_0_a_move_to_done_passes_when_the_merged_head_is_approved(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, path: str
) -> None:
    authority, move, _ = PATHS[path]
    scene = Scene(owner, make_client, migrated, authority=authority)
    scene.approve(SHA)
    _merged(migrated, scene.card, head=SHA)
    moved = move(scene)
    assert moved.status_code == 200, moved.text
    assert scene.status() == "done"
    assert all("override" not in entry for entry in _entries(owner, scene.card))


# --- what is compared (§6.4) -------------------------------------------------------------------


def test_a_merge_on_another_head_than_the_reported_one_passes_when_that_head_is_approved(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The merged head is compared with the card's approved heads, not with `report.head`."""
    scene = Scene(owner, make_client, migrated)
    scene.approve(OTHER)
    _merged(migrated, scene.card, head=OTHER)
    assert _view(owner, scene.card)["report"]["head"] == SHA
    assert _review_done(scene).status_code == 200
    assert scene.status() == "done"


def test_the_commit_the_merge_made_on_the_default_branch_is_never_the_merged_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A squash merge: `merge_sha` is another commit than the pull request's head. An approval
    of the head passes whatever `merge_sha` is, and an approval that happens to name
    `merge_sha` approves nothing that was merged."""
    scene = Scene(owner, make_client, migrated)
    scene.approve(THIRD)
    _merged(migrated, scene.card, head=OTHER, merge_sha=THIRD)
    _refused(_review_done(scene), merged=OTHER, approved=THIRD)
    scene.approve(OTHER)
    assert _review_done(scene).status_code == 200


def test_one_approval_short_is_counted_on_the_merged_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated)
    _review(scene.first, scene.card, head=SHA)
    _merged(migrated, scene.card, head=SHA)
    _refused(_review_done(scene), merged=SHA, approved=None, counted=1)
    _review(scene.second, scene.card, head=SHA)
    assert _review_done(scene).status_code == 200


def test_a_later_changes_withdraws_the_approval_of_the_merged_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated)
    scene.approve(SHA)
    _review(scene.second, scene.card, verdict="changes", head=SHA)
    _merged(migrated, scene.card, head=SHA)
    _refused(_review_done(scene), merged=SHA, approved=None, counted=1)


def test_an_agents_own_move_is_no_approval_and_a_humans_is_one(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3 "A human's own move": the move of a human of the project counts as its approval of
    the merged head before the check; an agent's counts nothing."""
    scene = Scene(owner, make_client, migrated, needed=1)
    _merged(migrated, scene.card, head=OTHER)
    _refused(_review_done(scene), merged=OTHER, approved=None, needed=1)
    assert _done(owner, scene.card).status_code == 200
    assert scene.status() == "done"


def test_a_human_who_holds_and_reported_the_card_gives_no_approval_by_its_move(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Nobody approves a head of a card they hold or reported themselves (§2.3)."""
    _policy(owner, done_authority="holder", head_approvals=1)
    card: str = owner.post(f"{PROJECT}/tasks", {"title": "Mine"}).json()["id"]
    assert owner.post(f"{PROJECT}/tasks/{card}/claim", {}).status_code == 200
    assert owner.post(f"{PROJECT}/tasks/{card}/report", _report()).status_code == 200
    _merged(migrated, card, head=SHA)
    _refused(_done(owner, card), merged=SHA, approved=None, needed=1)
    assert _status(owner, card) == "review"


def test_a_humans_signature_approves_the_head_of_the_report_it_signs(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Under `reviewer_and_tester` with two needed: the human tester's own completing
    signature and the human reviewer's stored one approve the reported head, which is the
    merged one. Two agents' signatures alone approve nothing."""
    _policy(owner, done_authority="reviewer_and_tester", head_approvals=2)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    reviewer = flow.human(make_client, migrated, "reviewing")
    factory.membership(migrated, project_id, "reviewer", trust="member", human_id=reviewer.id)
    tester = flow.human(make_client, migrated, "testing")
    factory.membership(migrated, project_id, "tester", trust="member", human_id=tester.id)

    def reported() -> str:
        card: str = owner.post(f"{PROJECT}/tasks", {"title": "A card"}).json()["id"]
        holder = flow.agent(make_client, owner)
        assert holder.post(f"{PROJECT}/tasks/{card}/claim", {}).status_code == 200
        assert holder.post(f"{PROJECT}/tasks/{card}/report", _report()).status_code == 200
        return card

    by_agents = reported()
    _merged(migrated, by_agents, head=SHA)
    assert _done(flow.agent(make_client, owner, role="reviewer"), by_agents).status_code == 200
    last = _done(flow.agent(make_client, owner, role="tester"), by_agents)
    _refused(last, merged=SHA, approved=None)
    by_humans = reported()
    _merged(migrated, by_humans, head=SHA)
    assert _done(reviewer, by_humans).status_code == 200
    assert _status(owner, by_humans) == "review"
    assert _done(tester, by_humans).status_code == 200
    assert _status(owner, by_humans) == "done"


def test_a_head_with_a_review_result_is_named_before_one_approved_by_signatures_alone(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """One approval needed. A human's signature approves the reported head, a review result
    another head, and the pull request was merged on a third: both are approved heads, and
    `details.approved_head` names the one with the review result. A signature has no seq and
    counts as older than every review result."""
    scene = Scene(owner, make_client, migrated, needed=1, authority="reviewer_and_tester")
    assert SHA > OTHER  # by the text alone the reported head would be the one named
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    signer = flow.human(make_client, migrated, "reviewing")
    factory.membership(migrated, project_id, "reviewer", trust="member", human_id=signer.id)
    _review(scene.first, scene.card, head=OTHER)
    signed = _done(signer, scene.card)
    assert (signed.status_code, signed.json()["status"]) == (200, "review")
    _merged(migrated, scene.card, head=THIRD)
    last = _done(flow.agent(make_client, owner, role="tester"), scene.card)
    _refused(last, merged=THIRD, approved=OTHER, needed=1)


# --- cards the rule does not check (§6.4) ------------------------------------------------------


@pytest.mark.parametrize("read", ["none", "open", "closed", "not_found"])
def test_a_pull_request_the_hub_has_not_observed_merged_is_not_gated(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, read: str
) -> None:
    """No stored read, or one that says `open` or `closed`, or that the forge does not have
    it: the rule is about a merge the hub has seen. Nobody approved anything."""
    scene = Scene(owner, make_client, migrated)
    if read == "not_found":
        _observe(migrated, found=False)
    elif read != "none":
        _observe(migrated, state=read, head=OTHER, names=(scene.card,))
    assert _review_done(scene).status_code == 200
    assert scene.status() == "done"


@pytest.mark.parametrize("kind", ["no_pull_request", "no_code"])
def test_a_report_without_a_pull_request_or_without_code_is_not_gated(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, kind: str
) -> None:
    scene = Scene(owner, make_client, migrated)
    _merged(migrated, scene.card, head=OTHER)  # a merged pull request 7 the report does not name
    if kind == "no_pull_request":
        again = _report(pr=None, pr_status="none")
    else:
        again = _report(
            code=False, head=None, branch=None, upstream=None, remote_head=None, pr=None,
            pr_status="none", why=None,
        )  # fmt: skip
    stored = scene.holder.post(f"{PROJECT}/tasks/{scene.card}/report", again)
    assert stored.status_code == 200, stored.text
    assert _review_done(scene).status_code == 200
    assert scene.status() == "done"


def test_a_card_without_a_report_is_not_gated(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    _policy(owner, done_authority="holder", head_approvals=2)
    holder = flow.agent(make_client, owner)
    card: str = owner.post(f"{PROJECT}/tasks", {"title": "A card"}).json()["id"]
    assert holder.post(f"{PROJECT}/tasks/{card}/claim", {}).status_code == 200
    assert _done(holder, card).status_code == 200
    assert _status(owner, card) == "done"


def test_moves_other_than_to_done_are_not_checked(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated)
    _merged(migrated, scene.card, head=OTHER)
    rework = scene.first.patch(f"{PROJECT}/tasks/{scene.card}", {"status": "in_progress"})
    assert rework.status_code == 200, rework.text
    assert _done(owner, scene.card, status="cancelled").status_code == 200


# --- the order of the refusals (§6.4) ----------------------------------------------------------


def test_without_done_authority_the_scope_refusal_comes_first(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated)
    _merged(migrated, scene.card, head=OTHER)
    refused = _done(scene.holder, scene.card)  # the holder is no reviewer
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"scope": "tasks:review"}


def test_an_open_dependency_answers_before_the_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated)
    other: str = owner.post(f"{PROJECT}/tasks", {"title": "First this"}).json()["id"]
    assert owner.patch(f"{PROJECT}/tasks/{scene.card}", {"depends_on": [other]}).status_code == 200
    _merged(migrated, scene.card, head=OTHER)
    refused = _done(scene.first, scene.card)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "dependencies_open")


def _stored_report(engine: Engine, card_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.card.c.report).where(t.card.c.id == card_id)).scalar_one()


def _in_review_with(engine: Engine, card_id: str, report: Any) -> None:
    """The card in `review` with `report` as its own: one that names pull request 7."""
    with engine.begin() as conn:
        conn.execute(
            update(t.card).where(t.card.c.id == card_id).values(status="review", report=report)
        )


def test_a_release_that_is_not_ready_answers_before_the_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A release card whose pull request was merged on an unapproved head, in a project
    without a probe: `release_not_ready` answers, not the head. Without that check the
    owner's own move would be one approval of two, and the head would refuse."""
    scene = Scene(owner, make_client, migrated)
    made = owner.post(
        f"{PROJECT}/tasks", {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}}
    )
    assert made.status_code == 201, made.text
    release: str = made.json()["id"]
    _in_review_with(migrated, release, _stored_report(migrated, scene.card))
    _merged(migrated, scene.card, head=OTHER)
    refused = _done(owner, release)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "release_not_ready")
    assert _status(owner, release) == "review"


def test_own_approvals_answer_before_the_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Outsiders' work without its own approvals, merged on an unapproved head: the
    own-approvals refusal answers, with its own details, not the head's."""
    _policy(owner, done_authority="holder", head_approvals=1)
    outsider = flow.agent(make_client, owner)
    card: str = owner.post(f"{PROJECT}/tasks", {"title": "A card"}).json()["id"]
    assert outsider.post(f"{PROJECT}/tasks/{card}/claim", {}).status_code == 200
    assert outsider.post(f"{PROJECT}/tasks/{card}/report", _report()).status_code == 200
    _merged(migrated, card, head=OTHER)
    stranger = flow.human(make_client, migrated, "stranger")
    with migrated.begin() as conn:  # an outsider's agent: its owner no member, its trust `outside`
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == outsider.id)
            .values(owner_id=stranger.id)
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == outsider.id)
            .values(trust="outside")
        )
    refused = _done(outsider, card)
    assert refused.status_code == 403, refused.text
    details = refused.json()["error"]["details"]
    assert details["reason"] == "own_approvals", details
    assert "merged_head" not in details
    assert _status(owner, card) == "review"


# --- the setting off: the gate reads nothing (§6.1) --------------------------------------------


def test_at_0_the_gate_sends_no_statement(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`approved_head.unapproved`, the one function the `PATCH`, the report with `done` and
    the hub's own close ask: at 0 it answers from the project row it is handed and sends
    nothing, on a card whose pull request was merged on an unapproved head. Above 0 the same
    call does read, so the count would show a read."""
    scene = Scene(owner, make_client, migrated, needed=0)
    _merged(migrated, scene.card, head=OTHER)
    with migrated.connect() as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == scene.card)).one()
        project = conn.execute(select(t.project)).one()
        for signatures in (True, False):  # as the moves ask it, and as the hub's own close does
            seen, answer = statements.count_answer(
                migrated,
                lambda signatures=signatures: approved_head.unapproved(
                    conn, card, project, signatures=signatures
                ),
            )
            assert (seen, answer) == (0, None)
    _policy(owner, head_approvals=2)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        seen, answer = statements.count_answer(
            migrated, lambda: approved_head.unapproved(conn, card, project)
        )
    assert seen > 0 and answer is not None


def test_at_0_a_move_to_done_costs_the_statements_it_costs_without_the_gate(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three cards alike, each in `review` with a report whose pull request was merged on an
    unapproved head, each moved to `done` by the same reviewer: the first so that a one-time
    write is not taken for the gate's, the second with the gate taken out, the third with it."""
    scene = Scene(owner, make_client, migrated, needed=0)
    _merged(migrated, scene.card, head=OTHER)
    report = _stored_report(migrated, scene.card)
    cards = [owner.post(f"{PROJECT}/tasks", {"title": f"Card {n}"}).json()["id"] for n in range(3)]
    for card in cards:
        _in_review_with(migrated, card, report)

    def move(card: str) -> int:
        seen, answer = statements.count_answer(
            migrated, lambda: _done(scene.first, card), async_engines=False
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["status"] == "done"
        return seen

    move(cards[0])
    with monkeypatch.context() as without:
        without.setattr(approved_head, "unapproved", lambda *_, **__: None)
        bare = move(cards[1])
    assert move(cards[2]) == bare


# --- a report with done (§6.6) -----------------------------------------------------------------


def _report_done(scene: Scene) -> Any:
    stored = scene.holder.post(f"{PROJECT}/tasks/{scene.card}/report", _report(done=True))
    assert stored.status_code == 200, stored.text
    return stored


def test_at_0_a_report_with_done_closes_the_card_as_before(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated, needed=0, authority="holder")
    _merged(migrated, scene.card, head=OTHER)
    assert _report_done(scene).json()["status"] == "done"


def test_above_0_a_report_with_done_is_stored_and_goes_to_review_on_an_unapproved_merge(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The pull request is already observed merged on a head that is not approved: the report
    is stored, the card goes to `review`, not `done`, and the answer is the card as after any
    report: no reason and no head, neither the merged nor an approved one."""
    scene = Scene(owner, make_client, migrated, authority="holder")
    scene.approve(THIRD)
    _merged(migrated, scene.card, head=OTHER)
    stored = _report_done(scene)
    assert stored.json()["status"] == "review"
    assert stored.json()["report"]["revision"] == 2  # stored
    assert OTHER not in stored.text and THIRD not in stored.text
    assert "head_approvals" not in stored.text
    assert scene.status() == "review"


def test_above_0_a_report_with_done_closes_the_card_on_an_approved_merge(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated, authority="holder")
    scene.approve(SHA)
    _merged(migrated, scene.card, head=SHA)
    assert _report_done(scene).json()["status"] == "done"


def test_above_0_a_report_with_done_is_not_held_back_before_the_merge_is_observed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = Scene(owner, make_client, migrated, authority="holder")
    _observe(migrated, state="open", head=SHA, names=(scene.card,))
    assert _report_done(scene).json()["status"] == "done"


def test_a_report_with_done_without_done_authority_is_refused_as_before(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The rule never stands in for done authority: refused, nothing stored."""
    scene = Scene(owner, make_client, migrated)  # `reviewer`: the holder has none
    _merged(migrated, scene.card, head=OTHER)
    refused = scene.holder.post(f"{PROJECT}/tasks/{scene.card}/report", _report(done=True))
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"scope": "tasks:review"}
    assert _view(owner, scene.card)["report"]["revision"] == 1


# --- the override (§6.4 "The override") --------------------------------------------------------


def _unapproved(owner: flow.Human, make_client: ClientFactory, engine: Engine) -> Scene:
    """A card in `review` whose pull request was merged on a head nobody approved; the
    owner's own move counts one of the two needed."""
    scene = Scene(owner, make_client, engine)
    _merged(engine, scene.card, head=OTHER)
    return scene


def test_a_human_admin_moves_the_card_to_done_with_a_reason_kept_in_the_history(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = _unapproved(owner, make_client, migrated)
    _refused(_done(owner, scene.card), merged=OTHER, approved=None, counted=1)
    moved = _done(owner, scene.card, head_override=WHY)
    assert moved.status_code == 200, moved.text
    assert moved.json()["status"] == "done"
    assert "head_override" not in moved.json() and "override" not in moved.json()
    [entry] = _entries(owner, scene.card)
    assert (entry["before"], entry["after"]) == ("review", "done")
    assert entry["override"] == {"gate": "head_approvals", "reason": WHY, "merged_head": OTHER}
    # No other entry has the key, and the `task_updated` of the move does not carry it.
    everything = owner.get(f"{PROJECT}/tasks/{scene.card}/history").json()["items"]
    assert [item["id"] for item in everything if "override" in item] == [entry["id"]]
    with migrated.connect() as conn:
        told = conn.execute(
            select(t.event.c.payload)
            .where(t.event.c.kind == "task_updated")
            .order_by(t.event.c.seq.desc())
        ).first()
    assert told is not None and told.payload["history"] == [entry["id"]]
    assert "override" not in told.payload and "head_override" not in told.payload
    assert WHY not in str(told.payload)


def test_the_reason_is_stored_as_sent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The hub refuses, never trims: 16 384 characters with white space at both ends."""
    scene = _unapproved(owner, make_client, migrated)
    reason = "  " + "x" * (approved_head.OVERRIDE_MAX - 4) + "\n\n"
    assert _done(owner, scene.card, head_override=reason).status_code == 200
    [entry] = _entries(owner, scene.card)
    assert entry["override"]["reason"] == reason


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (None, "required"),
        (5, "required"),
        (["why"], "required"),
        ("", "required"),
        (" \n\t ", "required"),
        ("x" * 16385, "too_long"),
    ],
)
def test_a_value_that_is_no_reason_is_invalid_and_nothing_takes_effect(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, value: Any, reason: str
) -> None:
    scene = _unapproved(owner, make_client, migrated)
    refused = _done(owner, scene.card, head_override=value, title="Renamed")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "invalid"
    assert refused.json()["error"]["details"]["fields"] == {"head_override": reason}
    view = _view(owner, scene.card)
    assert (view["status"], view["title"]) == ("review", "A card")


@pytest.mark.parametrize(
    "sent",
    [
        b"a NUL \\u0000 in it",
        b"half \\ud800 a pair",
        b"the low half \\udc00 alone",
    ],
    ids=["nul", "high_surrogate", "low_surrogate"],
)
def test_a_reason_no_database_stores_is_invalid_and_nothing_takes_effect(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, sent: bytes
) -> None:
    """A NUL, which PostgreSQL's JSON refuses, and a lone surrogate, which is no UTF-8: JSON
    carries both as escapes, and the key is not a `str` of the model, so nothing refused them
    before the route. `invalid`, never a 500 on the write, and never an entry whose history
    no reader can be answered."""
    scene = _unapproved(owner, make_client, migrated)
    body = b'{"status": "done", "title": "Renamed", "head_override": "' + sent + b'"}'
    refused = owner.raw("PATCH", f"{PROJECT}/tasks/{scene.card}", body)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "invalid"
    assert refused.json()["error"]["details"]["fields"] == {"head_override": "control_character"}
    view = _view(owner, scene.card)
    assert (view["status"], view["title"]) == ("review", "A card")
    assert _entries(owner, scene.card) == []  # and the history still answers
    with migrated.connect() as conn:
        assert conn.execute(select(t.card_history.c.override)).scalars().all() == [None]


def test_a_reason_with_a_paired_emoji_is_stored_and_read_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A surrogate pair is one character, as an escape and as UTF-8: stored and shown."""
    scene = _unapproved(owner, make_client, migrated)
    body = (
        b'{"status": "done", "head_override": "a pair \\ud83d\\ude42 and \xf0\x9f\x99\x82\\ttab"}'
    )
    moved = owner.raw("PATCH", f"{PROJECT}/tasks/{scene.card}", body)
    assert moved.status_code == 200, moved.text
    [entry] = _entries(owner, scene.card)
    assert entry["override"]["reason"] == "a pair 🙂 and 🙂\ttab"


@pytest.mark.parametrize("sent", [b"a NUL \\u0000 in it", b"half \\ud800 a pair"])
def test_who_sends_the_override_still_comes_before_such_a_character(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, sent: bytes
) -> None:
    """An agent learns nothing about the value, this refusal included."""
    scene = Scene(owner, make_client, migrated, authority="admin")
    _merged(migrated, scene.card, head=OTHER)
    admin = flow.agent(make_client, owner, role="admin")
    refused = admin.client.request(
        "PATCH",
        f"/api/v1{PROJECT}/tasks/{scene.card}",
        content=b'{"status": "done", "head_override": "' + sent + b'"}',
        headers=admin.auth | admin.key() | {"Content-Type": "application/json"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "humans_only"}


def _not_needed(answer: Any) -> None:
    assert answer.status_code == 400, answer.text
    assert answer.json()["error"]["code"] == "invalid"
    assert answer.json()["error"]["details"]["fields"] == {"head_override": "not_needed"}


def test_an_override_on_a_move_the_rule_would_not_refuse_is_not_needed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The merged head is approved: no override is recorded where none took place, and the
    card is not moved by that call."""
    scene = Scene(owner, make_client, migrated)
    scene.approve(SHA)
    _merged(migrated, scene.card, head=SHA)
    _not_needed(_done(owner, scene.card, head_override=WHY))
    assert scene.status() == "review"
    assert _entries(owner, scene.card) == []
    assert _done(owner, scene.card).status_code == 200


@pytest.mark.parametrize("case", ["at_0", "not_merged", "no_pull_request"])
def test_an_override_on_a_card_the_rule_does_not_check_is_not_needed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    scene = Scene(owner, make_client, migrated, needed=0 if case == "at_0" else 2)
    if case == "not_merged":
        _observe(migrated, state="open", head=OTHER, names=(scene.card,))
    else:
        _merged(migrated, scene.card, head=OTHER)
    if case == "no_pull_request":
        again = scene.holder.post(
            f"{PROJECT}/tasks/{scene.card}/report", _report(pr=None, pr_status="none")
        )
        assert again.status_code == 200, again.text
    _not_needed(_done(owner, scene.card, head_override=WHY))
    assert scene.status() == "review"


@pytest.mark.parametrize(
    "body",
    [
        {"title": "Renamed"},
        {"status": "in_progress"},
        {"status": "cancelled"},
        {"status": "review"},  # the status it has: no move
    ],
)
def test_an_override_in_a_patch_that_does_not_move_the_card_to_done_is_not_needed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, body: dict[str, Any]
) -> None:
    scene = _unapproved(owner, make_client, migrated)
    _not_needed(owner.patch(f"{PROJECT}/tasks/{scene.card}", {**body, "head_override": WHY}))
    view = _view(owner, scene.card)
    assert (view["status"], view["title"]) == ("review", "A card")
    assert _entries(owner, scene.card) == [] and _entries(owner, scene.card, "title") == []


def test_an_override_with_the_first_of_two_signatures_is_not_needed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """One signature moves nothing, so there is no refusal to lift; the signature is not
    kept either."""
    scene = Scene(owner, make_client, migrated, authority="reviewer_and_tester")
    _merged(migrated, scene.card, head=OTHER)
    _not_needed(_done(owner, scene.card, approve="review", head_override=WHY))
    assert not (_view(owner, scene.card).get("approvals") or {}).get("review")


def test_the_completing_signature_takes_an_override(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Under `reviewer_and_tester` the override rides on the signature that completes
    `approvals`: `approve` beside it stays applicable."""
    scene = Scene(owner, make_client, migrated, authority="reviewer_and_tester")
    _merged(migrated, scene.card, head=OTHER)
    assert _done(scene.first, scene.card, approve="review").status_code == 200
    _refused(_done(owner, scene.card, approve="test"), merged=OTHER, approved=None, counted=1)
    moved = _done(owner, scene.card, approve="test", head_override=WHY)
    assert moved.status_code == 200, moved.text
    assert scene.status() == "done"
    [entry] = _entries(owner, scene.card)
    assert entry["override"] == {"gate": "head_approvals", "reason": WHY, "merged_head": OTHER}


@pytest.mark.parametrize("value", [WHY, 5, ""])
@pytest.mark.parametrize("refusable", [True, False])
def test_an_agent_sends_no_override_whatever_it_holds_and_whatever_the_move(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, value: Any, refusable: bool
) -> None:
    """Who sends it comes before what it holds and before the move: an agent with every
    scope learns nothing from the answer."""
    scene = Scene(owner, make_client, migrated, authority="admin")
    _merged(migrated, scene.card, head=OTHER if refusable else SHA)
    scene.approve(SHA)
    admin = flow.agent(make_client, owner, role="admin")
    refused = _done(admin, scene.card, head_override=value)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "humans_only"}
    assert scene.status() == "review"


@pytest.mark.parametrize("value", [WHY, 5, ""])
@pytest.mark.parametrize("refusable", [True, False])
def test_a_human_without_project_admin_sends_no_override(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, value: Any, refusable: bool
) -> None:
    """A human reviewer holds the done authority and not the scope that sets the policy."""
    scene = Scene(owner, make_client, migrated)
    _merged(migrated, scene.card, head=OTHER if refusable else SHA)
    scene.approve(SHA)
    member = flow.human(make_client, migrated, "reviewing")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "reviewer", trust="member", human_id=member.id)
    refused = _done(member, scene.card, head_override=value)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"scope": "project:admin"}
    assert scene.status() == "review"


def test_the_override_does_not_stand_in_for_the_done_authority(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Under `done_authority: holder` a human admin who does not hold the card may not move
    it to `done`, with or without the override; once they hold it, they may."""
    scene = Scene(owner, make_client, migrated, authority="holder")
    _merged(migrated, scene.card, head=OTHER)
    plain = _done(owner, scene.card)
    with_override = _done(owner, scene.card, head_override=WHY)
    assert plain.status_code == with_override.status_code == 403
    assert with_override.json()["error"]["details"] == plain.json()["error"]["details"]
    assert "reason" not in plain.json()["error"]["details"]
    assert scene.status() == "review"
    with migrated.begin() as conn:  # the card comes to the admin (a takeover, an assign, §6.4)
        row = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == owner.id)
        ).scalar_one()
        conn.execute(
            update(t.card)
            .where(t.card.c.id == scene.card)
            .values(claim_holder=row, claim_instance=None, assigned_to=row)
        )
    assert _done(owner, scene.card, head_override=WHY).status_code == 200
    assert scene.status() == "done"


def test_the_override_lifts_no_other_refusal(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = _unapproved(owner, make_client, migrated)
    other: str = owner.post(f"{PROJECT}/tasks", {"title": "First this"}).json()["id"]
    assert owner.patch(f"{PROJECT}/tasks/{scene.card}", {"depends_on": [other]}).status_code == 200
    refused = _done(owner, scene.card, head_override=WHY)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "dependencies_open")
    assert scene.status() == "review"


def test_a_credential_in_the_override_is_refused_as_in_any_other_key(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§1.3: a reason that holds a string in the hub's credential format is refused before
    the route, without an excerpt; the card does not move and no override is kept."""
    scene = _unapproved(owner, make_client, migrated)
    fake = "mty1.crd-unknown.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    refused = _done(owner, scene.card, head_override=f"The token was {fake}, so we merged.")
    assert refused.status_code == 400, refused.text
    assert refused.headers["Maity-Error"] == "credential_in_payload"
    assert "mty1" not in refused.text and "crd-unknown" not in refused.text
    assert scene.status() == "review"
    assert _entries(owner, scene.card) == []
    with migrated.connect() as conn:
        kept = conn.execute(select(t.card_history.c.override)).scalars().all()
    assert fake not in str(kept)


# --- the history entry (§6.15) -----------------------------------------------------------------


def test_redacting_the_entry_takes_the_reason_and_keeps_the_gate_and_the_head(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    scene = _unapproved(owner, make_client, migrated)
    assert _done(owner, scene.card, head_override=WHY).status_code == 200
    [entry] = _entries(owner, scene.card)
    redacted = owner.post(
        f"{PROJECT}/tasks/{scene.card}/history/{entry['id']}/redact", {"reason": "names a person"}
    )
    assert redacted.status_code == 200, redacted.text
    for shown in (redacted.json(), _entries(owner, scene.card)[0]):
        assert shown["redacted"] is True
        override = shown["override"]
        assert (override["gate"], override["merged_head"]) == ("head_approvals", OTHER)
        assert override["reason"] == shown["before"]  # the same tombstone
        assert override["reason"]["redacted"] is True
    # An agent reads the tombstone without the redaction's reason (§8.5), and the head.
    [by_agent] = [
        item
        for item in scene.first.get(f"{PROJECT}/tasks/{scene.card}/history").json()["items"]
        if item["field"] == "status"
    ]
    assert by_agent["override"]["merged_head"] == OTHER
    assert by_agent["override"]["reason"]["reason"] is None
    with migrated.connect() as conn:
        stored = conn.execute(
            select(t.card_history.c.override).where(t.card_history.c.id == entry["id"])
        ).scalar_one()
    assert stored == {"gate": "head_approvals", "merged_head": OTHER}  # the text is gone


def _entry_row(redacted: bool) -> Any:
    return SimpleNamespace(
        id="hst-1",
        at=None,
        actor_membership=None,
        actor_session_id=None,
        actor_bridge=None,
        field="status",
        before="review",
        after="done",
        diff=None,
        redacted=redacted,
        redaction={"redacted": True, "reason": "r", "by": "hum-x", "at": "2026-12-27T00:00:00Z"},
        override=(
            {"gate": "head_approvals", "merged_head": OTHER}
            if redacted
            else {"gate": "head_approvals", "reason": WHY, "merged_head": OTHER}
        ),
    )


def _reader(trust: str, public: bool | None) -> Any:
    return SimpleNamespace(
        row=SimpleNamespace(trust=trust),
        project=SimpleNamespace(repository_public=public),
        principal_id="agt-reader",
        kind="agent",
        trust=trust,
    )


@pytest.mark.parametrize("redacted", [False, True])
@pytest.mark.parametrize("public", [None, False])
def test_a_reader_from_outside_reads_the_gate_alone_redacted_or_not(
    monkeypatch: pytest.MonkeyPatch, redacted: bool, public: bool | None
) -> None:
    """While the repository is not known to be public (`null` counts as private): neither
    the merged head, nor the reason, nor a tombstone in its place."""
    monkeypatch.setattr(clock, "rfc3339", lambda _at: "2026-12-27T00:00:00Z")
    shown = history.view(_entry_row(redacted), {}, _reader("outside", public))
    assert shown["override"] == {"gate": "head_approvals"}
    assert history.view(_entry_row(redacted), {}, None)["override"] == {"gate": "head_approvals"}


def test_a_reader_from_outside_reads_the_override_whole_once_the_repository_is_public(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(clock, "rfc3339", lambda _at: "2026-12-27T00:00:00Z")
    stored = {"gate": "head_approvals", "reason": WHY, "merged_head": OTHER}
    assert history.view(_entry_row(False), {}, _reader("outside", True))["override"] == stored
    assert history.view(_entry_row(False), {}, _reader("member", None))["override"] == stored


def _repository_public(engine: Engine, public: bool | None) -> None:
    """The hub's last look at the project's repository (§16.9), as the probe leaves it."""
    with engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=public))


@pytest.mark.parametrize("who", ["human", "agent"])
def test_a_reader_from_outside_reads_the_history_route_as_the_repository_is_known(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch, who: str
) -> None:
    """`GET …/tasks/{id}/history` end to end, for a signed-in human who is no member of a
    public project and for an agent with trust `outside`: the override of the `status` entry
    is `gate` alone while the repository is not known to be public, and whole once it is,
    before the entry is redacted and after it. No answer carries the reason once it is
    redacted, and none the merged head or the reason while the repository is not public."""
    # As `tests/test_outside_reads.py`: a hub that serves public pages, without the workers
    # that would look at the repository themselves and store what they find.
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)

    def serving(**kw: Any) -> Any:
        return make_client(**{"public_pages": True, **kw})

    owner = flow.human(serving, migrated)
    flow.project(owner, "maity", public_page="on")
    scene = _unapproved(owner, serving, migrated)
    assert _done(owner, scene.card, head_override=WHY).status_code == 200
    reader: Any
    if who == "human":
        reader = flow.human(serving, migrated, "reader")
    else:
        reader = flow.agent(serving, owner)
        stranger = flow.human(serving, migrated, "stranger")
        with migrated.begin() as conn:  # an outsider's agent: its owner no member
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == reader.id)
                .values(owner_id=stranger.id)
            )
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == reader.id)
                .values(trust="outside")
            )

    def read() -> tuple[dict[str, Any], str]:
        answer = reader.get(f"{PROJECT}/tasks/{scene.card}/history")
        assert answer.status_code == 200, answer.text
        [entry] = [item for item in answer.json()["items"] if item["field"] == "status"]
        return entry, answer.text

    whole = {"gate": "head_approvals", "reason": WHY, "merged_head": OTHER}
    for public in (None, False):
        _repository_public(migrated, public)
        entry, text = read()
        assert entry["override"] == {"gate": "head_approvals"}
        assert (entry["before"], entry["after"]) == ("review", "done")  # the entry itself is read
        assert WHY not in text and OTHER not in text
    _repository_public(migrated, True)
    assert read()[0]["override"] == whole
    [mine] = _entries(owner, scene.card)
    redacted = owner.post(
        f"{PROJECT}/tasks/{scene.card}/history/{mine['id']}/redact", {"reason": "names a person"}
    )
    assert redacted.status_code == 200, redacted.text
    entry, text = read()  # still public: the gate and the head, a tombstone for the reason
    assert entry["redacted"] is True
    assert (entry["override"]["gate"], entry["override"]["merged_head"]) == (
        "head_approvals",
        OTHER,
    )
    assert entry["override"]["reason"] == entry["before"]  # the same tombstone
    assert entry["override"]["reason"]["redacted"] is True
    assert entry["override"]["reason"]["reason"] is None  # the redaction's reason is not theirs
    assert WHY not in text and "names a person" not in text
    for public in (False, None):
        _repository_public(migrated, public)
        entry, text = read()
        assert entry["redacted"] is True
        assert entry["override"] == {"gate": "head_approvals"}  # no tombstone in its place
        assert WHY not in text and OTHER not in text and "names a person" not in text


# --- a caller from outside (§6.4) --------------------------------------------------------------


def test_an_outside_holder_is_refused_without_a_head_and_without_a_count(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Under `done_authority: holder` an agent with trust `outside` that holds a card is its
    done authority. While the repository is not known to be public its refusal carries the
    reason and `needed` alone, the other keys left out; once it is, all five."""
    _policy(owner, done_authority="holder", head_approvals=1)
    outsider = flow.agent(make_client, owner)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    card: str = owner.post(f"{PROJECT}/tasks", {"title": "A card"}).json()["id"]
    assert outsider.post(f"{PROJECT}/tasks/{card}/claim", {}).status_code == 200
    assert outsider.post(f"{PROJECT}/tasks/{card}/report", _report()).status_code == 200
    _review(reviewer, card, head=SHA)  # its own approval on the reported head (§2.3)
    _merged(migrated, card, head=OTHER)
    stranger = flow.human(make_client, migrated, "stranger")
    with migrated.begin() as conn:  # an outsider's agent: its owner no member, its trust `outside`
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == outsider.id)
            .values(owner_id=stranger.id)
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == outsider.id)
            .values(trust="outside")
        )
    refused = _done(outsider, card)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "head_approvals", "needed": 1}
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_public=True))
    _refused(_done(outsider, card), merged=OTHER, approved=SHA, needed=1)
    assert _status(owner, card) == "review"


def test_the_refusal_for_a_caller_from_outside_leaves_the_keys_out() -> None:
    unapproved = approved_head.Unapproved(OTHER, SHA, 2, 1)
    assert unapproved.refused(outside=True).details == {"reason": "head_approvals", "needed": 2}
    assert unapproved.refused().details == {
        "reason": "head_approvals",
        "merged_head": OTHER,
        "approved_head": SHA,
        "needed": 2,
        "counted": 1,
    }
    private = SimpleNamespace(repository_public=None)
    outside = SimpleNamespace(row=SimpleNamespace(trust="outside"), project=private)
    member = SimpleNamespace(row=SimpleNamespace(trust="member"), project=private)
    assert access.observation_hidden(outside) and not access.observation_hidden(member)
    public = SimpleNamespace(repository_public=True)
    assert not access.observation_hidden(SimpleNamespace(row=outside.row, project=public))
