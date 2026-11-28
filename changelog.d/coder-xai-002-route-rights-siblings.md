### Security

- hub: a request is forwarded only by a holder who may answer it, by the checks
  of answering (§2.3, §7): a holder lowered to guest, or one a proxy's call, a
  placement's consent request or a `humans_only` request shuts out, is refused
  with the answer's reasons, and the request stays where it is. The one a
  request was filed by or for is refused as `self_answer`, as on answering.
- hub: a card's creator resolves its notes only while the creator holds
  `tasks:write`; a creator lowered to guest no longer resolves a note on the
  strength of having created the card. `tasks:admin` still resolves. Removing a
  link already took `tasks:write` first; a test now holds it, replay included.
- hub: the contract text reads (`GET …/tasks/{id}/contract`, `GET
  …/contract`) cost their caller one of 20 a minute whenever a read reaches the
  forge, from the choice of the source (the App's installation, the owner's
  token) on, refused as `rate_limited` with `Retry-After`; a read the kept head and
  text answer costs nothing. The kept texts are bounded at 256 per process.
