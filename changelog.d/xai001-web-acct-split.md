### Changed

- web: `js/notify-settings.js` is split: a project's Settings → Mine (own minutes, start tab, leaving the
  project) is `js/project-mine.js` and the language helpers are `js/languages.js`, both loaded right
  after it; the time-zone lists of the account's Settings and of a jour fixe series come from one helper,
  `M.dom.zoneList`, each field keeping its options and their order; the account tab tables name the time
  zone on Settings. No text, id or behaviour changes (tsk-eed6xxgbssxn, part 3 of 3).
