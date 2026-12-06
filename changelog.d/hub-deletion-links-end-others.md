### Security

- hub: `POST /auth/sessions/end-others` also ends the caller's sessions that
  still owe the second factor or the enrolment (§2.8.2, §2.8.5). They are in
  no session list, so "End my other sessions" left them open: whoever held
  the first factor could still finish that sign-in. "Who may end which
  session" (§2.6.5) holds for them as for a listed session. An enrolment
  session that was ended (by this call, a password change or any other
  end) no longer completes its sign-in at its next call when the policy
  has stopped asking for the enrolment: that call is `unauthenticated`,
  and no sign-in is recorded.
