### Changed

- hub: `MAITY_FORGE_GITHUB_APP_SLUG` must be a GitHub App slug: lower-case letters, digits and
  `-`, not the App's URL. Any other value, a slug with spaces or a newline around it included,
  stops the hub at start, with a message that names the setting. Operators with the slug in URL
  form (`https://github.com/apps/<slug>`) or any other non-slug form must fix it before upgrading;
  the hub refuses to start otherwise. Such a slug built an installation link that led nowhere.
