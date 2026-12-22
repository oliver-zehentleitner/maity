### Changed

- hub: the row lock on a human, an agent profile or an organisation
  (`SELECT id … FOR UPDATE`) is one statement in the new module
  `principal_locks` (`lock_principal`, `lock_human`, `lock_row`) instead of
  twelve inline copies. Each caller locks the same table as before and
  raises on a missing row only where it did. `avatars.lock_owner` and
  `cross_chats.lock_owner` are gone; moderation and the public profile
  switch call `principal_locks.lock_principal`.
- ci: the MariaDB run on a pull request also starts for a module that
  locks through `principal_locks`; its path list gains
  `principal_locks.py`, `moderation.py`, `routes/avatars.py`,
  `routes/me_session.py` and `tests/test_principal_locks.py`, and loses
  none.
