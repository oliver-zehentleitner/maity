### Changed

- ci: two local composite actions hold the install steps that were copied
  between jobs: `install-cli-isolated` (the CLI in an environment of its own,
  with input `runner` for the runner package; web-e2e and join-smoke) and
  `install-hub-locked` (the hub from its hashed locks, bash on Linux and
  PowerShell on Windows, with inputs `python` and `extra-requirements`;
  web-e2e, join-smoke and join-windows). A change to the actions runs the jobs
  that use them. `tools/test_workflows.py` now also holds the checkouts inside
  `.github/actions/` and checks that every local action a workflow names exists.
- ci: `hub-mariadb.yml` says next to its `runs-on` why it has no
  `github.event_name == 'push'` term.
