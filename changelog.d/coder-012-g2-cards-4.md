### Fixed

- hub: the `task_updated` of a contract card whose arbiter a member's removal reset now
  carries `history: []`, like every other `task_updated` (§6.15, §8.2); it had no `history`.
- hub: the `task_updated` of a jour fixe proposal's card that a redaction rewrote now carries
  the new title when the title changed and the project's state (`project_state`); it carried
  neither. The body stays out of it, as for every `task_updated` (§8.2, §20.8). A field
  that holds its placeholder already, such as a proposal's title copied by the adoption, is
  no longer written again or named in `fields`.
- hub: on a card held with no lease end, `POST …/release` and `POST …/assign` by another
  member answer `409 lease_active` with `details.lease_until: null`, and a claim answers
  `409 already_claimed` with `details.lease_until: null` and `expired: false`; each answered
  `500` before.
- hub: a held card with no lease end now needs a takeover, as the contract says: an agent's
  `assign`, `release` or `PATCH assigned_to` of it is `409 takeover_required`; a `PATCH`
  passed before, and `assign` and `release` answered `lease_active` (§6.19).
- hub: moderation's removal of a message, a jour fixe statement included, now takes the
  project lock first, the same as the group route (tsk-wfmyqaye48m7).
