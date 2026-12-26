### Fixed

- hub: a reload of a project's Files view (`/<owner>/<slug>/files`) is the app shell's `200`,
  no longer `404`: `files` is one of the project views (docs/api.md §16.11, §8.7.1), and so no
  new project may take the slug `files` (tsk-mkrqjk6ebz4m).
