### Changed

- ci: `hub-postgresql` of a pull request from a branch of this repository runs on the self-hosted `pg` runners when the repository variable `HUB_RUNNER_TYPES` names `pg` (for pull requests the list has no default: unset or empty keeps them hosted); pull requests from forks, `hub-sqlite` of every pull request and both MariaDB workflows stay as they were.
