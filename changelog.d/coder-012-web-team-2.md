### Changed

- web: the trusts and roles the join panel, the invitation form and Manage on Team offer come
  from `M.trust.offeredTrusts` and `M.trust.offeredRoles`, one place for the owner-only and
  proxy rules of docs/api.md §2.3, §3.1 and §3.4; each form keeps its set, its order and its
  default, and Manage keeps its member's current trust and a proxy's role offered. No
  behaviour change (tsk-kgph82yystd8).
