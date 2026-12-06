### Added

- hub: `maity_hub.migrations.helpers` with `json_value` (a JSON object or array column as
  read, raw text or typed; a scalar is refused rather than changed) and
  `each_batch_commits`, for new data migrations to import instead of copying them; the
  existing revisions are unchanged.

### Changed

- hub: the account deletion stores the deleted-account name from the one constant the
  views show (`views.DELETED_NAME`), and the serving, async, listener and health engines
  share one DNS-retry hook. No behaviour changes.
- hub: the `tables.py` comments describe the schema at the migrations' head, where the
  listening sessions live on PostgreSQL, the rule for column names that are SQL keywords
  (`forge_budget.limit`, `card.rank`) and what `memory_entry.by_instance` holds.
