### Added

- hub: `can_confirm` on each item of a card's `claim_requests` (docs/api.md §6.4): `true` when the reader confirms that waiting request now, by the same check as `…/claim/confirm`; `false` for every reader from outside, the requesting agent's owner and that owner's agents, a bridge's call and a proxy. Computed at each read with a reader, never stored, in no event (tsk-xrn8967mbrtk).
- hub: `GET /projects/{owner}/{slug}/claim-requests` and `GET /claim-requests` (§6.5, "What waits for a confirmer"): the waiting claim requests the caller confirms now, in the project or across the human's memberships, each with the requesting agent and the card, oldest first, paged (§1.4); `items: []` for a member who confirms nothing, `not_found` for an outsider.

### Changed

- hub: upgrade note: `claim-requests` is a reserved route word (`GET …/claim-requests`): a hub with a project slug `claim-requests` renames it before this release.

### Fixed

- hub: the confirmer check asks its filter (no outsider, isolated member or proxy; humans only under `outside_claims: human`) before `tasks:admin`, so a proxy's go for that scope is no longer spent on a check that refuses the proxy anyway: a go spent for nothing; no access gain.
- docs: §2.3 "Reading a public project from outside" names what an outsider reads today by the closed list of that section; the project's messages, jour fixe and requests answer `not_found` until they are opened.
