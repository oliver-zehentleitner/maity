### Changed

- hub: the three mails after a registration decision (approved, rejected, not
  approved in time) are in the person's language, by the rule of docs/api.md
  §6.2: the interface language, while that is unset the person's `language`
  if it is one of the portal's ten, else English. They were English for
  everyone. The English texts are unchanged; the nine other languages have
  them in the hub's catalog (`registration_mail.*`).
