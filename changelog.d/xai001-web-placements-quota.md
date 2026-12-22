### Changed

- web: `placement_quota` refusals read `details.limit` first (falling back to legacy `details.max`, and to numberless wording when neither is a valid non-negative integer, with no fallback to `policy.max_placements` or a literal `8`); `placements.js` consolidates refusal formatting into one module-level `said(err)` helper and removes `said` from `runnerPart`'s return value; Project settings `max_placements` drops the copied `PLACEMENTS_DEFAULT = 8` and shows an `above_ceiling` refusal at the field with `details.ceiling` (tsk-cghs51sathfh).
