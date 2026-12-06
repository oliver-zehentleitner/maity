### Security

- hub: `POST /auth/sessions/end-others` also ends the caller's sessions that
  still owe the second factor or the enrolment (§2.8.2, §2.8.5). They are in
  no session list, so "End my other sessions" left them open: whoever held
  the first factor could still finish that sign-in. "Who may end which
  session" (§2.6.5) holds for them as for a listed session.
