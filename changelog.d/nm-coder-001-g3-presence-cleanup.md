### Changed

- hub: the migration `20261215095643_nl_request_id` withdraws every per-episode
  not-listening notice that is still open and still named by a session, and every open
  digest request filed before its lines were stored, then drops
  `agent_session_project.not_listening_request_id`. Each withdrawal writes the addressee's
  `personal_request_withdrawn` record, but no `request_withdrawn` event is written for such
  a notice. A withdrawn digest is filed again by the next hourly pass while an instance is
  away, so an owner can be without a digest request for up to an hour. The hourly digest
  pass and the end of an episode no longer look for these requests.
- hub: the background warnings of the listening registry and the wake-up listener carry
  the exception that caused them.
