// Words of the contract that more than one page shows: a card's label and status, a contract's
// state, a project's state, a pull request's state and checks, a member's presence. Moved out of js/dom.js (tsk-0911am9f8bre);
// M.words.word reads them, and M.dom.word stays the same function (web/context/rendering.md).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  // A value the hub adds later reads as it comes.
  const WORDS = {
    label: { fix: () => M.t("cards.label.fix"), feature: () => M.t("cards.label.feature"), chore: () => M.t("cards.label.chore") },
    status: {
      proposed: () => M.t("board.status.proposed"), open: () => M.t("board.status.open"), in_progress: () => M.t("board.status.in_progress"),
      blocked: () => M.t("board.status.blocked"), review: () => M.t("board.status.review"), done: () => M.t("board.status.done"),
      cancelled: () => M.t("board.status.cancelled"),
    },
    contract: { proposed: () => M.t("board.contract.state.proposed"), final: () => M.t("board.contract.state.final") },
    project: {
      plan: () => M.t("state.plan"), build: () => M.t("state.build"), review: () => M.t("state.review"),
      launch: () => M.t("state.launch"), archived: () => M.t("state.archived"),
    },
    pr: { open: () => M.t("board.pr.state.open"), merged: () => M.t("board.pr.state.merged"), closed: () => M.t("board.pr.state.closed") },
    // A pull request's or a commit's checks as the forge reports them (§6.11, §6.13); a required
    // check's status (§6.6) adds cancelled and missing.
    checks: {
      success: () => M.t("board.checks.success"), failure: () => M.t("board.checks.failure"), pending: () => M.t("board.checks.pending"),
      none: () => M.t("board.checks.none"), unknown: () => M.t("board.checks.unknown"),
      cancelled: () => M.t("board.checks.cancelled"), missing: () => M.t("board.checks.missing"),
    },
    // A member's or an instance's presence (§5.3), with the states the organisation tree says of an
    // instance (revoked, dormant, §6.17). A page that has nothing to say for no presence says so itself.
    presence: {
      online: () => M.t("chat.presence.online"), away: () => M.t("chat.presence.away"), offline: () => M.t("chat.presence.offline"),
      paused: () => M.t("chat.presence.paused"), revoked: () => M.t("chat.presence.revoked"), dormant: () => M.t("org.fleet.dormant"),
    },
  };
  const word = (set, value) => (WORDS[set] && Object.hasOwn(WORDS[set], value) ? WORDS[set][value]() : value);

  M.words = { word };
  // The name the views read on M.dom since before the split, kept there.
  M.dom.word = word;
})(window.Maity);
