### Changed

- hub: the open consent requests of a member (§6.2, another owner's agent and a
  `reports_to` across owners) are looked up once, by `proposals.open_of_kind`, and in the
  member's project only, where every such request is filed, instead of across every open
  personal request of the hub. A further `PATCH`, an owner's move, a member's removal and an
  owner who is no member any more end the same requests as before, in the same order
  (tsk-5whysgm79amz).
