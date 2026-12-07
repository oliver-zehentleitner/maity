### Security

- cli: `maity release show` prints each checklist item's text quoted (`> `) on lines of its
  own under the item, so no line of that text reads as a line of the command's output.
- cli: maity no longer lets git take a directory laid out as a bare repository, committed
  inside a work tree, for the repository, so such a directory can no longer supply its own
  configuration (`core.sshCommand` and the like). Every git the CLI runs refuses a bare
  repository it finds by itself (`safe.bareRepository=explicit`, git 2.38 and later), and
  outside a runner placement maity refuses on its own, with any git, to start git where git's
  discovery would reach such a directory before the clone's `.git`.
- cli: the body of every answer the CLI reads from the hub keeps to the call's timeout as a
  whole, chunk framing and trailers included, not per socket read, so a hub or proxy that
  sends it a byte at a time no longer holds a command past the timeout; a body is read up to
  32 MiB (an error envelope 64 KiB, a join or pairing credential 64 KiB) and one past that is
  refused, not read to its end. Connecting and the status line and headers keep the timeout
  per socket operation, as before.
