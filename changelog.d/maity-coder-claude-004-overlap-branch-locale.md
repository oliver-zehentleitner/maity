### Fixed

- tools: `tools/overlap.sh` reads a pull request row whose branch name goes
  beyond ASCII (`日本/ブランチ`) the same way in every locale. Under Git for
  Windows' bash in the C locale, the `[:space:]`/`[:cntrl:]` class refused
  such a row and stopped the check with exit 2. The branch name is now
  tested only for the ASCII space and control bytes, each named, and the
  row's other fields by ASCII-only patterns. A name with a Unicode space or
  a C1 control now passes in a UTF-8 locale as well (tsk-enwdjj893ebj).
