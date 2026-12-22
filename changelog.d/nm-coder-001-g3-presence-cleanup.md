### Changed

- hub: the migration `20261215095643_nl_request_id` withdraws every per-episode
  not-listening notice that is still open and still named by a session, and every open
  digest request filed before its lines were stored (class `info`, no proposal, no asker),
  then drops `agent_session_project.not_listening_request_id`. Each withdrawal writes the
  addressee's `personal_request_withdrawn` record, but no `request_withdrawn` event is
  written for such a notice and no bell fires for any of them. A withdrawn digest is filed
  again by the next hourly pass while an instance is away, so an owner can be without a
  digest request for up to an hour. The hourly digest pass and the end of an episode no
  longer look for these requests.

### Fixed

- hub: the hourly not-listening digest pass and a change of `not_listening.mode` find the
  owner's digest by its whole identity (class `info`, no proposal, no asker, its stored
  lines), so an owner's open chat-access consent request is no longer taken for a digest
  and withdrawn.
- hub: the background warnings of the listening registry and the wake-up listener carry
  the exception that caused them.
