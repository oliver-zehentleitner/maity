### Changed

- web: `make -C web check` compares the word lists the fixture hub and the dashboard copy from the
  hub (reserved first segments, slug words, built-in roles and their scopes, an admin agent's roles,
  the paths a maintenance window lets through) with the hub's sources, and fails on a new
  difference; the two lists that drift today are named in the check until they are fixed.
- web: the fixture hub keeps one helper each where it had two copies (mail readiness, a
  conversation's activity, the conversation lists' band cut); its answers are unchanged.
