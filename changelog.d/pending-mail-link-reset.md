### Fixed

- hub: an account that waits for approval can sign in by the link by mail
  and reset a forgotten password, as docs/api.md §2.7.5 and §2.10 say.
  Both were refused for any account that was not active: no mail was
  sent and the person had no way in until the approval. The link, the
  code and the reset now work for a pending account; the session they
  lead to is the same restricted pending session as after a password
  login, never in good standing, and a disabled account still gets
  neither.
