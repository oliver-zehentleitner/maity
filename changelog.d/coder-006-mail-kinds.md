### Changed

- hub: internal clean-up with no change in behaviour (tsk-0tm1b0kcc112): the eight mail budget
  kinds (notification, security, verification, invitation, sign-in, second factor, password
  reset, registration) are one table, `mail.kinds.KINDS`, with each kind's budget field,
  environment name, default, whether it is dropped over its budget and whether its waiting mail
  is counted. The outbox's budgets, the mail settings' fields, defaults and stored settings, the
  environment's parsing and the settings overview's mail entries are derived from it. The admin
  view's keys, the environment names, the defaults and the error messages stay as they were.
  The admin view's mail counters take two statements instead of four, and the three waiting
  counts (security, verification, invitation) are read at one moment.
