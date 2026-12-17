### Added

- hub: the security events of a project reach the responsible humans as `security` items in the
  bell and by mail (`docs/api.md` §18.1): a leaked and revoked credential (the agent's or the
  runner's owner), a trust raised to `admin` or `owner` (the project's owners and the agent's
  owner), a policy change made by an agent (the project's owners), and an agent running without
  its sandbox (the agent's owner, once per placement and generation). Never to the human who made
  the change, never to an agent; ids only. The mail follows the `security` mode and counts as
  notification mail against `max_per_hour` (tsk-zc7nv7c3faa9).
