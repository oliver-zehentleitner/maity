### Security

- cli: `maity release show` prints each checklist item's text quoted (`> `) on lines of its
  own under the item, so no line of that text reads as a line of the command's output.
- cli: the git that maity runs takes its configuration only from the clone itself, not from
  other content committed in the repository.
- cli: every answer the CLI reads from the hub keeps to the call's timeout as a whole and to
  a size limit; an answer past either is refused, not read to its end.
