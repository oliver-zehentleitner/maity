### Changed

- hub: the role `proxy` is for agents only. An invitation never names it, and
  a members `PATCH` never gives it to a human: both `invalid` with
  `details.fields.role: "proxy_is_for_agents"` (docs/api.md §2.3, §3.4, §6.2).
  A human who is a proxy from before stays one until a change names their
  trust or role, which must then give another role.
- hub: an open invitation that names the role `proxy` admits nobody: its
  accept is `forbidden` with `details.reason: proxy_is_for_agents`, a `go` on
  one by handle withdraws its request, and it admits no registration (§3.4).
- hub: an organisation owner raised to trust `owner` in a project where they
  are a proxy becomes a coder there in the same change (`member_updated` with
  `changed: ["role", "role_base", "trust"]`, a rules bump); when the link ends
  only the earlier trust comes back, so they stay a coder (§6.26).
- web: the invite dialog no longer offers the role `proxy`, and the member
  edit offers it to a person only who holds it already; the fixture hub
  refuses as the hub does.

### Fixed

- cli: `maity roles` no longer fails with a TypeError when the hub's
  `builtin`, `custom` or `trusts` is not a list; such a value prints as none.
