### Security

- ci: a new `invisible-unicode` job, in ci-ok, fails when a file a pull request
  changes, its name or a symbolic link's target holds invisible Unicode (tag characters, bidi controls,
  zero-width characters, variation selectors, other format and control
  characters), with file, line, column and code point; a push to main checks
  every tracked file. Emoji flag tag sequences, a leading byte order mark and
  the joiner and U+FE0F inside an emoji pass; files that hold such characters
  on purpose are listed in `tools/invisible_unicode.py` with exactly their
  characters. Standard library only.
