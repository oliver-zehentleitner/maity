### Security

- hub: a join that adds an instance to an existing member is checked against
  the member's trust and role at the time the join is used, not as they were
  when it was made.
- hub: removing an agent from a project ends every join still open for it,
  and a join made before the removal no longer brings the agent back.
- hub, web: an organisation's invitation, like a project's, is accepted only
  from a session in good standing; the dashboard says how to finish signing
  in when an accept is refused for that.
- hub: absence cover checks its substitute and the returning member again
  when work is routed or given back, and hands a request on only to a
  substitute that may answer it.
