### Added

- docs: contract draft for signing up and signing in with GitHub or GitLab (docs/api.md §2.11,
  with pointers in §1.3, §2.1, §2.3, §2.6.1, §2.6.5, §2.6.6, §2.7.1, §2.7.5, §2.8.2, §2.8.4 and
  §12; not built yet). The providers are github.com, gitlab.com and self-hosted GitLab hosts on
  the operator's own sign-in list. Each is off by default and has its client secret in a Secret.
  A provider sign-in is a first factor beside the password. An unknown identity's address is
  mailed by the hub before an account exists. A provider session is in good standing only with
  TOTP or "This was me". Linking an identity needs the password and step-up, and no provider
  token is kept.
