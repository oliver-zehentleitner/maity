### Changed

- cli: every call to the hub (a signed call, `get_text`, the join and pairing exchanges) keeps
  one deadline over its whole exchange: resolving the name, connecting to each of its
  addresses, the TLS handshake, the status line, the headers and the body. A hub or proxy
  that sends its answer, its head included, a byte at a time ends the call at its timeout,
  on Linux, macOS and Windows alike, not after a socket timeout per read; the outcome is a
  lost connection (`network`), which `maity wait` retries.
- cli: each address of the hub's name gets only what is left of the call, and none is tried
  with nothing left; an address of a family the machine cannot open (IPv6 where it is off)
  moves on to the next one.
- cli: an answer the deadline cut is no answer: a body cut at its end is not returned as
  text or reported as invalid JSON, and a refusal's status counts only when its head came
  whole before the deadline.
