### Changed

- hub: the mention rule (§8.6) is written once. `mentions.resolve_among` resolves a text among
  the members it is given: aliases, the human with that current handle first,
  `ambiguous_mention`, instances and their successors, and the caps. A project's texts read
  the project's members for it, a cross-project chat reads its participants, and both call
  it. One `mentions.known_instances` looks up the named instances for both, and one
  `mentions.charge` counts pings on either limiter. The one difference between the two chat
  kinds is kept as a parameter: in a project's text an instance mention names an instance of
  the agent's membership in that project, in a cross-project chat one of any of its active
  memberships. Every answer, error code and error body stays as it was, and so does the
  statement count (tsk-s8ss5vewfjg8).
