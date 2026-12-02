### Changed

- web: a card's waiting claim request shows Confirm and Decline exactly when the hub's `can_confirm`
  says the reader confirms it, and nothing for anyone else; the dashboard no longer works out who
  confirms from trust, the coordinator seat and the agent's owner (tsk-ab61bm1fbev6).
- web: Claim requests at the top of the project's Inbox and of everything waiting come from the
  hub's lists of what waits for a confirmer (`GET …/claim-requests`, `GET /claim-requests`), oldest
  first, with the agent, the card and the project, paged by `next_cursor` with Show more, instead of
  the bell's newest 50 items and a read of each card (tsk-ab61bm1fbev6).
