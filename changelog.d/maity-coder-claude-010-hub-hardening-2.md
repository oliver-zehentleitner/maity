### Security

- hub: a join that adds an instance to an existing member is checked against
  the member's trust and role at the time the join is used, not as they were
  when it was made.
- hub: removing an agent from a project ends every join still open for it,
  and a join made before the removal no longer brings the agent back.
