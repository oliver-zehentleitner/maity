### Changed

- hub: one `Content-Length` rule for every request (`net.content_length`), the forge webhook's
  strict one: exactly one line of ASCII digits. Outside the webhook a length with a sign, a space
  or tab, an underscore, a comma list, or a repeated `Content-Length` line no longer counts as a
  declared length: such a body is no longer refused unread by that number, but read up to the
  route's cap and refused past it, as a body without a length. A plain length over the cap is
  refused unread as before (tsk-1mkd2n9x3phr).
- hub: forge and outbound clean-up, behaviour unchanged: the forge reads always pass `raw_cap`
  on (the compatibility path for old test fakes is gone); one `errors.require_secret_key` for the
  `409 secret_key_missing` of the forge token, the webhook secret and the second factor; one
  `net.header_values` reads request headers for the webhook and the client address (the join
  host keeps its own exact match on the lower-case `host` line); `forge_webhook.matches` returns the slug it matched; two unused parameters are dropped
  (tsk-1mkd2n9x3phr).
- hub: the capped reader checks each chunk before keeping it, so the body it holds never
  passes the route's cap; a body over the cap is refused with the same `413 payload_too_large`
  as before (tsk-1mkd2n9x3phr).
- hub: the shared forge budget and the stored probe source catch only what a database that does
  not answer raises (SQLAlchemy's errors and `OSError`), so a fault in their statements is raised
  instead of being logged as the sharing being down (tsk-1mkd2n9x3phr).

### Fixed

- hub: a forge webhook delivery whose `Content-Length` is a non-ASCII digit (`²`) or longer
  than Python reads as a number is `413 payload_too_large` like any other malformed length, not
  `500 internal` (tsk-1mkd2n9x3phr).
