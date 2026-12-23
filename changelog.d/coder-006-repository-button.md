### Added

- hub: a public project page's data carries `repository_platform` (§16.9):
  `github`, `gitlab` (a self-hosted GitLab the operator lists in
  `MAITY_FORGE_HOSTS`, or one the project's forge setting names, included) or
  `null` for any other forge. A change of the forge setting renders the page
  again at once. Public page format 6: every stored public page is rendered
  once more at the first start.

### Changed

- hub, web: the public project page's button to the code reads "Repository"
  whatever the forge, as in the member view, instead of "GitHub" or "GitLab"
  by the address; it carries the member view's mark of the forge (GitHub,
  GitLab, or a branch for any other) and, on GitHub and GitLab, the accessible
  name "Repository on GitHub" or "Repository on GitLab" in the reader's
  language.
