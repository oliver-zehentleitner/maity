### Fixed

- hub: the bell lists and counts the `mail_disabled` item while the address stays disabled,
  however old, and once per human, however often the address was disabled; it reads as read and
  leaves `counts.inbox` as soon as the address is set again and verified, or removed
  (`docs/api.md` §18.2, §18.7). Before, it went after 30 days and stayed counted until then
  (tsk-n4k3tkacestm).
