### Added

- web: `i18n/glossary.md` has a checklist a translation goes through
  before review, one line per class of error the reviews of `es`, `fr`, `it`
  and `pt` kept finding, each with how to check it.
- web: `tools/check.py --family '<glob>'` lists, per language, the key and
  text of each key the glob matches (`*.security`), so two words for one
  term show before review; `make check` is unchanged.
