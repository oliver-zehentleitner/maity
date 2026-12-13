### Changed

- hub: a GitHub App installation token mint the forge refused with an answer is answered
  with the same refusal for 60 seconds without a new request; linking, unlinking or
  replacing the installation's link, or a change of its status, asks again at once.
- hub: `GET /me/forge` is limited to 20 calls a minute per human; beyond it the call is
  `rate_limited` with `Retry-After`, before the forge is asked anything.
- hub: sending mail has one deadline over the whole SMTP conversation (20 seconds from
  the connection on, the name's resolution before it), however the server paces its
  replies and however many of the name's addresses it tries; past it the outcome is
  `timeout`, and a reply it cut is no reply (a cut `250` to the data is no delivery).
- cli: a call to the hub has one deadline over its whole exchange: the connection to each
  of the name's addresses, the TLS handshake, the status line, the headers and the body,
  on Windows too; a body it cut is no answer (a network error), never partial text or
  invalid JSON.
