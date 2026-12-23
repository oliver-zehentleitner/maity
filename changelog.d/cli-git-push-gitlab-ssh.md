### Added

- cli: `maity git push` pushes to a repository the runner records as GitLab's, over ssh, where
  the runner also wrote a `push_ssh` record beside the `push` record: the ssh program, the
  socket of an ssh agent that holds the repository's push key, the port and the host's keys.
  maity reads no key. ssh gets one fixed argument list: no configuration file, no identity
  file, no agent but the record's, the record's host keys only and checked strictly, no
  prompt, no proxy, no forwarding. Every check of the GitHub push runs first, in the same
  order; the default branch, tags and every other shape stay refused. No runner writes the
  record yet, so a GitLab repository is still refused, now with words that name the missing
  push key. Not on Windows, and not under Codex.

### Changed

- cli: the refusal of `maity git push` on a GitLab repository without a `push_ssh` record no
  longer says "works on GitHub only"; it says that the runner offers no push key for the
  repository. A GitHub repository's push is unchanged.
- docs: `cli/README.md` has a section on `maity git push`; `docs/runners.md` describes the
  `push_ssh` record under "GitLab repositories"; `docs/agents.md` names `maity git push`
  beside `git push`.
