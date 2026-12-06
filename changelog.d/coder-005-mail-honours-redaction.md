### Fixed

- hub: a notification mail waiting to be sent (an SMTP retry, mail switched off, a budget)
  is rebuilt when an event it quotes, or a request's or card's title it shows (in a
  personal request and a claim notice too), changed since it was built, a redaction
  included. The waiting mail is not sent; its items are mailed again with the next pass,
  as they are now: a redacted one is left out, and a mail whose every item was redacted is
  not sent at all. A change committed while the mail is being handed to the mail server
  is too late for it; display names, project names, chat names and jour fixe topics are
  not compared (docs/api.md §18.5, tsk-a2w4amwa5mte).
- hub, on upgrading: notification mails still waiting from before the upgrade are not sent
  as built. Once, at the first pass, each is rebuilt from its items where the hub can still
  tell them, and otherwise dropped (its items stay in the bell); the log says how many in
  one line. Security and other mails are sent as before.
