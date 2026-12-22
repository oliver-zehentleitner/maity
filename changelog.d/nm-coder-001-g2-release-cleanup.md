### Changed

- hub: internal clean-up with no change in behaviour (tsk-z1kfnakwa15z):
  - the probe reads the open release's pull request numbers (`releases.pr_numbers`) instead of
    computing the whole release view;
  - the `forge_observation` row is read, replaced and stamped in one module
    (`maity_hub/observations.py`);
  - a report's observation reads the card's recent `probe_observed` events once;
  - the probe's two error guards share one except chain, and the sweep reads on one connection;
  - a release's version is read from `release_version` alone, and the unused
    `releases.PR_STATES` is gone.
