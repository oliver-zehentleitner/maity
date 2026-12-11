### Changed

- hub: the forge keeps one answer per token and repository on whether the repository is
  public, private, not found or moved, read by the check before a read with the operator's
  token (at most 10 minutes old) and by the question whether a 404 of a branch, tag, commit,
  pull request or issue is an answer (at most 5 minutes old). A repository is kept under its
  lower-case name, so two spellings share one entry and a refusal drops it for both. A 404
  with the operator's token now asks the repository once instead of twice, and a repository
  that turned private since the last read is refused there instead of taken as a missing
  ref (§11.4).
