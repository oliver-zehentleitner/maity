### Changed

- web: internal clean-up with no change in behaviour (tsk-k1qt4bt2hpgf, first step of the shell's
  clean-up): a project's Settings view, its sub-tabs and the forms of every section move out of
  `js/app.js` into `js/project-settings.js`, verbatim. `js/app.js` hands it `M.projectLink`,
  `M.releasedDay`, `M.forgeName` and `M.OWN_LINKS`; the overview's Set the repository names the
  field to focus through `M.projectSettings.focusOn`. The smoke test pins the scopes' views, titles
  and header words, the Settings forms that are one select, a reason and a save, the focus Set the
  repository asks for, and the project marks in the inbox and the chats first.
