### Fixed

- web: Account → Security → Sessions no longer leaves out a held mail-address change when the
  notification settings cannot be read: a line says the page could not check whether one is
  waiting, with the hub's reason, where the Approve and Reject block would be. The sessions, the
  unread security alerts and the settings are now read together instead of one after another,
  and when the sessions and the alerts both fail the sessions' reason is still the one said,
  whichever of the two fails first;
  a failed sessions or alerts read is said as soon as it is known, even while the settings
  read is still waiting for its answer;
  the new text is in all ten catalogs (tsk-eed6xxgbssxn, part 1 of 3).
