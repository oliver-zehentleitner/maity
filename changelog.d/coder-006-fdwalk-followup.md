### Fixed

- cli: the shared descriptor walk reads the names it is given once, and a
  file it refuses as not regular or too large is reported as such even
  when closing it then fails; `maity join --pointer` keeps such a refusal
  the same way.
