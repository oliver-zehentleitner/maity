### Changed

- docs: `docs/api.md` no longer describes a change of an agent profile's
  owner, since there is none: §6.3 says once that a profile's owner never
  changes, and the passages on an owner change are gone (§5.3 the digest
  moving to the new owner, §6.1 and §6.4 the change as a fifth way into
  the restricted-access set and the `left` event with `cause:
  owner_changed`, §6.23, §7 and §15.7 the notices withdrawn and filed
  again to the new owner, §9.5 the group-chat leave with `reason:
  owner_changed`) (tsk-d8ezd8sqe66m).

### Removed

- hub: the reactions to an agent profile's owner change that no route can
  trigger, with their tests: the Keep the Why notice withdrawn and filed
  again to a new owner, the unused `owner_id` filter of
  `cross_chats.profile_left`, and `owner_changed` among the restricted-set
  causes (tsk-d8ezd8sqe66m).
