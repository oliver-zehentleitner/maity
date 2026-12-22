### Changed

- hub, tests: the second factor's gate is held path by path. One test case
  per stored session state, policy, factor, address and standing that
  `second_factor.state` tells apart, each with what the gate makes of it:
  among them an enrolment session under `off`, an enrolment session under
  `email` whose address was verified once and is lost, and the second
  step's life (5 minutes by TOTP, 15 by mail, expired at the minute and
  not before), which no test held. The calls a second-step, an enrolment
  and a moved session reach, the in-place completion of an enrolment
  session nothing asks of any more, `GET /auth/session` of a session that
  owes a step and `GET /auth/second-factor` over the same matrix are held
  too. A second file pins how often a request reads the factor's row
  today: once for a full session's call and never under `off`, 6 times
  for `GET /auth/session` at the second step, 4 or 6 in enrolment, 5 or 6
  for `GET /auth/second-factor`, and 16, 14 and 7 for a `GET /bootstrap`
  with a project of a second-step, an enrolment and a full session. The
  repeated reads stay: a full session gains nothing from reading the row
  once, and one read per call would change what a call decides while an
  enrolment commits. Tests only; the hub is unchanged (tsk-b66k55admewq).
