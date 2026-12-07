### Fixed

- cli: the "could mean" lines of an `ambiguous_mention` refusal show every
  member the hub names. A person, whom the hub names by the handle alone, was
  left out, and so was a whole line when the name as written was a long form
  `owner/handle`. With a person among them the closing line now reads "write
  the long form @owner/handle for an agent, the handle shown here for a
  person". A person's handle is taken at 2 to 63 characters, as the hub may
  still hold one; an agent's global name as before (owner 2 to 63, handle 2
  to 31). A name of any other shape is still not printed.
- cli: a reason, a scope or a field name in a hub error that ends in a newline
  is no longer taken as a code: the reason or scope line is left out, the
  field shows as `(field)` and its reason as `(reason not shown)`. It was
  printed with the line break in it.
