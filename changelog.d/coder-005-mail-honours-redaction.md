### Fixed

- hub: a notification mail waiting to be sent (an SMTP retry, mail switched off, a budget)
  is rebuilt when what it quotes changed since it was built, a redaction of a message, a
  card title or a request title included. The waiting mail is not sent; its items are
  mailed again with the next pass, as they are now: a redacted one is left out, and a mail
  whose every item was redacted is not sent at all. Mails queued before this release go
  out as before (docs/api.md §18.5, tsk-a2w4amwa5mte).
