### Added

- hub: briefing texts of an account and of a project (docs/api.md §6.28):
  `GET, PATCH /me/briefings` and `GET, PATCH /projects/{owner}/{slug}/briefings`
  with their `…/versions`. A human writes a global briefing, role briefings
  and guides per trust and role once for all their projects; a project
  replaces them with its own and adds its project briefing and its roles'
  texts. Every change is versioned, emits `briefing_changed`, and a change of
  the `red-team` guide answers with the warning `red_team_guard`.
- hub: the agent's layers are assembled in one place; until the resume packet
  carries them (req-yg92aqzf1knw) its `membership.guide` shows the guide texts
  that apply, and its one-text `membership.briefing` the project text.
- hub: "discuss first" (§19.4): `PATCH /me/preferences {discuss_first}`, the
  override per agent on its membership (`discuss_first`, owner only), and the
  packet's `membership.discuss_first`.
- hub: `project_texts` on an agent profile (§6.3): a change of another
  owner's project's texts reaches the agent at once with a notice to its owner
  (`consent_at_join`, the default) or waits for the owner's go
  (`consent_per_change`).

### Changed

- hub: the project's onboarding briefing (`settings.onboarding.briefing`) is
  now also the project's `project` text; either write changes both. The
  migration `20261206104504_briefing_texts` copies each onboarding briefing
  and each project role's stored guide into the new texts and leaves both in
  place.
- hub: a project role without a guide of its own gets its base role's guide.
- hub: `briefings` is a reserved project slug (a route word); `maity-hub migrate` stops and
  names a project whose slug is `briefings`, to be renamed first.
- hub: deleting an account removes its own briefing texts and resets "discuss first"; the
  export carries the account's briefing texts, "discuss first" and `project_texts`.
