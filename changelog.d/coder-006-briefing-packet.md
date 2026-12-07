### Changed

- hub: BREAKING for API clients and for agents on CLI 0.1.0 and 0.1.1: the resume
  packet's `membership.briefing` is now the layered briefing of docs/api.md
  §5.2 and §6.28, an object `{notice, layers}` with each layer's text, scope,
  author and version (the guides, the global, role and project briefings, the
  agent's own text and the "discuss first" sentence), no longer one text. The
  maintainer allowed the break within `v1` without a transition during the
  beta (§1.6). CLI 0.1.0 and 0.1.1 print the whole object raw as one quoted
  text under "Your briefing, as the humans of this project wrote it for you:"
  and no "Your position"; the CLI that reads the layered briefing is 0.1.2 or
  later, released with hub 0.1.5.
- hub: the view of what an agent is told (`GET …/members/{id}/briefing`,
  §19.3.1) shows the same layers; `own_owner_global` carries its text only for
  the agent's owner, and a held layer after the owner's `no` carries no
  `pending_version`.
- hub: an agent with trust `outside` gets its guides, its own owner's global
  briefing and its own text, not the project's `owner_global`, `role` or
  `project` layers.
- cli: `maity resume` and `maity join` print the layers: the guides under
  "Your position", the other layers under "Your briefing" after the notice,
  each headed with its layer, author and version, a text an agent wrote
  labelled as that agent's, and "(a newer version waits for your owner's go)"
  on a waiting layer. A packet of an older hub still prints as before.
- web: the onboarding settings no longer have a default-briefing field; they
  set whom a new member checks in with.

### Removed

- hub: BREAKING: `membership.guide` and the one-text briefing fields
  `briefing_source`, `briefing_by` and `briefing_version` are gone from the
  resume packet and from the view of §19.3.1 (the member view keeps the
  membership's own `briefing`, `briefing_by` and `briefing_version`).
- hub: BREAKING: `settings.onboarding.briefing` is refused as `invalid` with
  `details.fields["settings.onboarding.briefing"]: "moved"`; the project's
  briefing is its `project` text (`PATCH /projects/{owner}/{slug}/briefings`).
  `GET` no longer shows a briefing in the setting, and the setting no longer
  feeds the `project` text. Until 0.1.6 the hub keeps an unread copy of the
  `project` text in the stored setting, never returned, so after a rollback
  a 0.1.4 hub shows that briefing in the setting again and its dashboard
  keeps it on a change there; a 0.1.4 `PATCH` that sends the setting without
  a briefing still removes it, as it always did there. The upgrade needs the
  full stop of `deploy/scripts/helm-upgrade.sh`; docs/upgrade/0.1.5.md has
  the rule after a rollback and how to set a removed briefing again.
