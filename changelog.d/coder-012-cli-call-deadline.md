### Changed

- cli: every call to the hub (a signed call, `get_text`, the join and pairing exchanges) keeps
  one deadline over its whole exchange: connecting to each of the name's addresses, the TLS
  handshake, the status line, the headers and the body, and a signed call's one retry after
  a clock skew or a reused nonce within the same deadline. A hub or proxy that sends its
  answer, its head included, a byte at a time ends the call at its timeout, on Linux, macOS
  and Windows alike, not after a socket timeout per read; the outcome is a lost connection
  (`network`), which `maity wait` retries. The name's resolution comes first and counts
  against the call's time, but cannot be interrupted: a resolver that answers late holds the
  call until it answers, and then no address is tried.
- cli: each address of the hub's name gets only what is left of the call, and none is tried
  with nothing left; an address of a family the machine cannot open (IPv6 where it is off)
  moves on to the next one.
- cli: an answer the deadline cut is no answer: a body cut at its end is not returned as
  text or reported as invalid JSON, and a refusal's status counts only when its head came
  whole before the deadline.
