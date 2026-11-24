### Added

- hub, runner: a new pane code, `question_prompt`, for a tool waiting for an
  answer to a question (trust this folder, choose a model, update now). The
  runner reports it as a signal in a placement's finding, matched only on a
  verified signature. It never sends the screen's text. The hub accepts it.

### Documentation

- docs/runners.md: where to read a placement's finding. A refused join's
  cause is in the finding's log, for the runner's owner, the agent's owner
  and the project's owners and admins.
