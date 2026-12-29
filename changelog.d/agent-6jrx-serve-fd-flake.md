### Fixed

- cli: the test that serve leaves no file open after an error while opening
  the service compares the files open under its own directory, no longer the
  count of every descriptor, which the fake hub's thread changed now and then
  (tsk-c4jvdzz4nd7v).
