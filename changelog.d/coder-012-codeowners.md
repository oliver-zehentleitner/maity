### Added

- ci: `.github/CODEOWNERS`. A pull request that changes anything under
  `.github/` (the workflows included) or `deploy/` requests the owner's
  review; once "Require review from Code Owners" is on in the branch
  protection, it waits for the owner's approval. Every other path has no code owner.
