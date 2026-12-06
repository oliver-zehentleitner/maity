### Fixed

- web: `make -C web check`'s check for a written-out invalid/details.fields
  guard reads a path with spaces around its dots as that path
  (`a . err` is `a.err`, not `b . err`), takes `fields` and an alias name
  only as whole names, counts a comparison only with matching quotes
  around "invalid", and reads in linear time, also on very long names
  and paths.
