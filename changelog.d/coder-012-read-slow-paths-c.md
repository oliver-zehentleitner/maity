### Changed

- hub: internal clean-up with no change in behaviour (tsk-m49x61yesmb6, PR C): who may read a
  picture (§6.10) is decided for a whole page at once (`avatars.readable`, of which
  `avatars.may_read` is one id) by the same rule, with one read of the pictures and one of the
  public ones per page: the contact lists, an organisation's page and a person's listed
  agents. The caller's memberships are read in the statement that reads the target's. A
  contact list costs the same statements for 1 person as for 5 (9 and 37 before, 8 after).
