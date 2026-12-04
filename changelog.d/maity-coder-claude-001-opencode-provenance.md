### Security

- runner: the managed OpenCode install also requires the package's npm provenance before
  the download: an in-toto Statement v1 of SLSA v1 provenance for exactly
  `@opencode/cli-<target>@<version>` with the tarball's SHA-512, built by
  `.github/workflows/release.yml` of `github.com/anomalyco/opencode`, read from an
  attestations answer of at most 1 MiB. A version without it, naming another source, or
  whose answer cannot be read, is refused (`installer_failed`, `provenance: …`). Presence and content only: no signature,
  certificate or transparency-log entry is verified yet. The SHA-512 check stays.
