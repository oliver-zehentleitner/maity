### Added

- hub: the instance key (`MAITY_SECRET_KEY`) can now be rotated. Set the new key as
  `MAITY_SECRET_KEY` and the old one as `MAITY_SECRET_KEY_OLD` (chart:
  `secretKey.old.existingSecret`), roll out, and run `maity-hub rekey` in a hub pod until it
  prints `left with old key 0`; then remove the old key, roll out, and run `rekey` once more.
  While both keys are set the hub reads what either key sealed and writes with the new one.
  `rekey` reseals the credential verifiers, second-factor secrets, forge tokens, webhook secrets
  and a stored SMTP password, is safe to stop and run again, and `--dry-run` only counts. If a
  value opens with neither key, it refuses and writes nothing. Recovery codes cannot be
  resealed: `rekey` counts the humans who have such codes, and those humans must make new
  ones before the old key is removed. Known sources from before the rotation that did not sign
  in during it count as new afterwards. With several replicas, run the rotation's upgrade with
  one replica (deploy/helm/maity-hub/README.md, "Rotating the instance key"). The migration
  `20261202130000_key_ids` adds a nullable `key_id` column to `recovery_code` and
  `known_source`.
