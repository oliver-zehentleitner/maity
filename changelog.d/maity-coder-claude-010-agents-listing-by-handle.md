### Security

- cli: the runner's own listing of a directory tree (the agents' files at its first look, a
  push key agent's directory, the scratches `gc` reads) goes into directories by handle: a
  name is looked at relative to the directory that holds it, and gone into only when it is a
  directory and no link at the moment it is opened. What is listed always lies below the
  directory that was asked for; that directory itself may still be a link to one. Results
  and their order are unchanged. The look for a former run's push key agents takes a name
  under `agents` for a placement's only when it has a placement id's shape
  (tsk-1n85bfjsd5bs).
