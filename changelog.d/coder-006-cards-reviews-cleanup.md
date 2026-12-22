### Changed

- hub: internal clean-up with no change in behaviour (tsk-es10trywfqs7): the lookup of the
  cards whose report names a pull request (a review result named only by `#<n>`, a merge's
  close and its ticker item) reads only the cards that may match, narrowed in SQL, and still
  compares the number in Python; the ticker's linked cards no longer read card titles and
  bodies. A membership's member id is one helper (`views.member_id`), a group chat's people are
  built on the card history's member read, and review delivery states "active, not removed,
  not isolated" once. The proposals module describes every kind of proposal, not only a
  consent to the owner.
