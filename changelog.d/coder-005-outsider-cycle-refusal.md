### Security

- docs: the contract (§6.4, §2.3) says that the cycle check on a write of
  `depends_on` or `parent` runs over the whole graph, cards and release
  cards a writer from outside does not read included, and that its
  `invalid` answer names only the field (`"cycle"`), never a card, a
  release or the path; the one bit such a refusal tells, that a hidden
  link exists, is accepted as in `dependencies_open` and `has_children`.
  A hub test holds the answer for a cycle through a hidden card.
