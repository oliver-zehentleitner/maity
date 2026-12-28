### Changed

- hub: no handle may take the full shape of a human's or an agent profile's id (`hum-` or `agt-`
  and 12 characters of lower-case Crockford base32), so that a field taking a person or an agent
  by id or by handle can always read such a string as the id (§6.24, "The new handle"). It is
  `invalid` with `details.fields.handle: "reserved"` for registration, a rename of a person, an
  organisation or an agent profile, `POST /orgs`, `POST /agents`, a join or a placement that
  creates a profile, and `maity-hub owner create`. A handle of that shape given before keeps
  working; given up, it stays its holder's alias and cannot be taken back.
