### Changed

- hub: a GitHub App installation token mint the forge refused with an answer is answered
  with the same refusal for 60 seconds without a new request; linking, unlinking or
  replacing the installation's link, or a change of its status, asks again at once.
- hub: `GET /me/forge` is limited to 20 calls a minute per human; beyond it the call is
  `rate_limited` with `Retry-After`, before the forge is asked anything.
- hub: sending mail has one deadline over the whole SMTP conversation (20 seconds from
  the connection on), however the server paces its replies; past it the outcome is
  `timeout`.
- cli: a call to the hub has one deadline over its whole exchange: the connection, the
  TLS handshake, the status line, the headers and the body.
