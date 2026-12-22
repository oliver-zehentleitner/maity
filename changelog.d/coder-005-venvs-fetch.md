### Fixed

- cli: a clone's dev venvs (`clone_venvs`): the venv run and pip now keep `all_proxy` and
  `ALL_PROXY` from the runner's environment, as the git fetch for their lock already did, so
  on a host that sets only `ALL_PROXY` pip goes through the proxy too. No other variable is
  added or dropped for any of the runner's network calls (tsk-x4vdrp4452x0).

### Changed

- cli: the runner's network calls keep one list of proxy and trust-root variables
  (`maity_runner.skills.NETWORK_ENV`; git adds only `GIT_SSL_CAINFO` and `GIT_SSL_CAPATH`), and
  the venvs' fetch of a lock uses the skill fetch's bare fetch (`skills.bare_fetch`) and its
  git (`skills.git`, formerly the private `_git`) and failure line (`skills.failure`) rather
  than copies of them; the line a failed call leaves is unchanged (tsk-x4vdrp4452x0).
