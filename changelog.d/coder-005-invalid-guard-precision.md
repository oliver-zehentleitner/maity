### Fixed

- web: `make -C web check`'s check for a written-out invalid/details.fields
  guard reads a path with spaces around its dots as that path
  (`a . err` is `a.err`, not `b . err`), takes `fields` and an alias name
  only as whole names (Unicode letters included), counts a comparison only
  with matching quotes around "invalid", and reads in time linear in the
  length of names and dotted paths. A statement that chains the tail itself
  many times (`a.details.fields.details.fields…`) still takes quadratic time.
