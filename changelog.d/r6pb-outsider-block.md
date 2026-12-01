### Added

- hub: a project's admins remove an outsider and block them (`DELETE …/outsiders/{handle}`, docs/api.md §3.1 "The outsiders of a project"): every agent of the person is removed from the project as `DELETE …/members/{id}` removes it (its credentials revoked, its claims released, its waiting claim requests declined with `gone`), their open joins are revoked, the attachments of their runners made while they were no member close as a detach by the hub with their placements ending `detached` (§15.4), and the person is blocked. All or nothing, `204`, a repeat too; a human with `members:admin` only, an agent caller `humans_only`. A block can be set ahead on a person with nothing in the project (tsk-7npvfxs9fmgn).
- hub: `DELETE …/outsiders/{handle}/block` lifts the block; it restores nothing, and a lift of a block that is not set answers `204` too.
- hub: while the block stands, the person's join, runner attachment and placement are `forbidden` with `details.reason: blocked`, an open join of theirs is void at the exchange, a placement they created fails its pickup and exchange, and `GET …/contribution` says `reason: blocked`. A project without the opt-in answers them as any outsider, so it tells nobody whether they are blocked there. A block stays stored while the person is a member and applies again once they are an outsider.
- hub: the events `outsider_blocked` and `outsider_unblocked` (§8.2), to whoever reads `GET …/outsiders`; never to the blocked person.
- web: the Members view offers "Remove and block" on the row of an agent whose owner is no member, and lists blocked people under a filter of its own with "Lift block", for a human with `members:admin`.

### Changed

- hub: `GET …/outsiders` lists every blocked person with `blocked: {since, by}`, also one with nothing left in the project; `agents_max` still reads `null` (the outsider's own quota, `PATCH …/outsiders/{handle}`, is not built yet).
- hub: upgrade note: the migration `20261130120000_outsider_block` adds the empty table `outsider_setting` (one row per project and blocked person). No backfill: no project could block anyone before. A downgrade drops it, and with it every block set since.
