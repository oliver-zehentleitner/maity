### Fixed

- cli: the runner's first look at a target's agents' files no longer fails when a start
  beside it renames a file there at that moment. It did since the push key's agent (#2819,
  #2822, in cli 0.1.3): the log said `push key: the agents' files on <target> could not be
  listed for agents of an earlier run: FileNotFoundError` (`OSError` where the agents run as
  another user) and the look was put off by a minute, with or without a push key configured.
  Closes on that target waited that minute and repeated their scratch part and its log lines
  at every tick (a `scratch left on <target>` line each time for a scratch that is a link).
  Where the runner lists the files itself, a name that is gone when the listing looks at it
  is now left out and the listing goes on; any other error fails it as before. Where the
  agents run as another user or on an ssh host, a listing that fails is made once more and
  only then counts as failed, so a listing that truly fails now costs two calls before it is
  put off (tsk-p5d5nza8vkt3).
