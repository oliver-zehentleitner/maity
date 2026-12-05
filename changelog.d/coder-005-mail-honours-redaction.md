### Fixed

- hub: a notification mail waiting to be sent (an SMTP retry, mail switched off, a budget)
  is rebuilt when what it quotes changed since it was built, a redaction of a message, a
  card title or a request title included, in a personal request and a claim notice too. The waiting mail is not sent; its items are
  mailed again with the next pass, as they are now: a redacted one is left out, and a mail
  whose every item was redacted is not sent at all (docs/api.md §18.5, tsk-a2w4amwa5mte).
- hub, on upgrading: notification mails still waiting from before the upgrade are not sent
  as built. Once, at the first pass, each is rebuilt from its items where the hub can still
  tell them, and otherwise dropped (its items stay in the bell); the log says how many in
  one line. Security and other mails are sent as before.
