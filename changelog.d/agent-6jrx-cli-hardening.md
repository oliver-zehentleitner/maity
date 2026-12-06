### Security

- cli: `maity release show` prints each checklist item's text quoted (`> `) on lines of its
  own under the item, so no line of that text reads as a line of the command's output.
- cli: every git the CLI runs refuses a bare repository it finds by itself
  (`safe.bareRepository=explicit`), so a directory laid out as one and committed inside a
  work tree can no longer supply its own configuration (`core.sshCommand` and the like) when
  maity runs git in it. Needs git 2.38 or later; an older git ignores the setting.
- cli: the CLI's reads from the hub keep to the call's timeout as a whole, not per socket
  read, so a hub or proxy that sends its answer a byte at a time no longer holds a command
  past it; an answer's body is read up to 32 MiB (an error envelope 64 KiB, a join or pairing
  credential 64 KiB) and one past that is refused, not read to its end.
