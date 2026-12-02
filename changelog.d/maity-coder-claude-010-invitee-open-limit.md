### Changed

- hub: the limit of ten invitations to one person, by handle from projects and
  from organisations together, counts the invitations open to that person now
  instead of every invitation of the last 24 hours. An invitation accepted,
  declined, revoked, voided or expired no longer holds a place, so one issuer's
  revoked invitations no longer keep everyone else from reaching the person.
  One whose expiry a maintenance window moved counts for as long as it stays
  open. Over the limit, `Retry-After` is the seconds until the first open
  invitation expires, rounded up, at most 24 hours (tsk-1vxx9p9gmjjp).
