### Added

- hub: `policy.head_approvals` (`docs/api.md` §6.1), how many approvals make
  a head of a card an approved head: an integer from 0, set by a human with
  `project:admin` and a reason. It is 0, which is off, for every existing and
  new project, so nothing changes for a project that does not set it, and
  every policy the hub serves carries the key. A migration adds the column.
- hub: `GET /projects/{owner}/{slug}/pulls/{number}/approved-head`
  (`docs/api.md` §11.7) answers a member, for a pull request's number, which
  head of it is approved (§2.3, "Approved head"): the card whose report names
  it, the head the hub observed, the approvals that count and, without an
  approved head, the reason. It asks the forge nothing and writes nothing. A
  value above 0 does not refuse a move to `done` yet, and the cli's merge
  command follows.
- hub: `pulls` is a reserved project slug (a route word); `maity-hub migrate` stops and
  names a project whose slug is `pulls`, to be renamed first.
