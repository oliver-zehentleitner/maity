### Added

- hub, runner: a new pane code, `question_prompt`, for a tool waiting for an
  answer to a question (trust this folder, choose a model, update now). The
  runner reports it as a signal in a placement's finding, matched only on a
  verified signature. It never sends the screen's text. The hub accepts it.
  No harness has such a signature yet, so no runner reports it so far.
- runner: the first verified pane signature. Codex 0.172.0 waiting at its
  sign-in onboarding reads as `login_prompt` in a placement's finding. A
  signature is matched on whole lines of the screen, so the same words
  shown in code, a diff or a log never count.
- docs/runners.md: where to read a placement's finding. A refused join's
  cause is in the finding's log, for the runner's owner, the agent's owner
  and the project's owners and admins.
