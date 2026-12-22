### Added

- docs: contract for the end of an agent session and a lead's restart request (docs/api.md §5.3
  and §6.35, with pointers in §1.3, §1.7.1, §6.2, §6.5, §7, §8.2, §12 and §13; not built yet).
  The hub names three ends of a session: a revocation that is not a replacement, a runner's
  report after which the placement starts nothing by itself, and the agent's own
  `POST /me/session/end` (`maity end`). Each emits `member_session_ended` once per session and
  project to the same-owner boss, the coordinator, the admins and the agent's owner, waking the
  boss and a coordinator agent only while the instance holds cards; card titles and checkpoints
  are composed for each reader. It takes the place of `holder_stalled` with `session_ended`;
  `claim_expired` stays. A lead of the agent may ask its owner to start an instance that is out
  again (`POST …/members/{id}/instances/{instance}/restart-request`, `maity restart-request`):
  the hub files a personal request with the options `restart` and `not_now`, composes its text,
  and acts on neither answer. Its card lines, too, are composed for each reader's own card
  access, the owner's and the asking lead's apart.
