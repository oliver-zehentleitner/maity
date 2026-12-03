### Fixed

- tools: `tools/overlap.sh` reads a pull request row whose branch name goes
  beyond ASCII (`日本/ブランチ`) the same way in every locale. Under Git for
  Windows' bash in the C locale, the `[:space:]`/`[:cntrl:]` class refused
  such a row and stopped the check with exit 2. The branch name is now
  tested only for the ASCII space and control bytes, each named. A name with
  a Unicode space or a C1 control now passes in a UTF-8 locale as well. The
  row's number and commit are matched against the ASCII digits and hex
  letters listed one by one instead of the ranges `[0-9]` and `[0-9a-f]`,
  which in a German or US English UTF-8 locale took an Arabic-Indic digit or
  accented letters; such a line now stops the check as an unexpected line
  (tsk-enwdjj893ebj).
