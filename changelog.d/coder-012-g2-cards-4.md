### Fixed

- hub: the `task_updated` of a contract card whose arbiter a member's removal reset now
  carries `history: []`, like every other `task_updated` (§6.15, §8.2); it had no `history`.
- hub: the `task_updated` of a jour fixe proposal's card that a redaction rewrote now carries
  the new title when the title changed and the project's state (`project_state`); it carried
  neither. The body stays out of it, as for every `task_updated` (§8.2, §20.8).
- hub: on a card held with no lease end, `POST …/release` and `POST …/assign` by another
  member answer `409 lease_active` with `details.lease_until: null`, and a claim answers
  `409 already_claimed` with `details.lease_until: null` and `expired: false`; each answered
  `500` before (tsk-wfmyqaye48m7).
