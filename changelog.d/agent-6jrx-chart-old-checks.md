### Changed

- deploy: the chart's check renders each way of removing `secretKey.old` over a set old Secret,
  and `secretKey.old.key: null` (the old key from its Secret under the default key name); the
  upgrade guide's step 5 and the `old` comment in values.yaml say that deleting the `old` block
  is not enough with `--reuse-values` or another values file that still sets it.
