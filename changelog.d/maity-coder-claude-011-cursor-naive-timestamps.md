### Fixed

- hub: a list's `cursor` whose time has no zone, or lies outside the range
  of dates once it is in UTC, is refused as `400 invalid` with
  `details.fields.cursor`, like every other cursor the hub did not give.
  Until now it was a `500 internal` on the lists paged by a time (cards by
  `order=updated`, a card's history and notes, claim requests, takeovers,
  pending attachments, invitations, memory, jour fixe rounds, conversations,
  cross-project chats, contacts, reports, registrations, runner enrollments,
  maintenance changes). `GET /admin/orgs`, which pages by handle and took
  any time in its cursor, refuses such a cursor too. Nothing changes for a
  cursor the hub handed out: each carries its time in UTC.
