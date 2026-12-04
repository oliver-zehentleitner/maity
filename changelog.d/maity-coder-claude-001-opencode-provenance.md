### Security

- runner: the managed OpenCode install also requires the package's npm provenance before
  the download: an SLSA v1 provenance for exactly `@opencode/cli-<target>@<version>` with
  the tarball's SHA-512, built by `.github/workflows/release.yml` of
  `github.com/anomalyco/opencode`. A version without it, or naming another source, is
  refused (`installer_failed`, `provenance: …`). Presence and content only: no signature,
  certificate or transparency-log entry is verified yet. The SHA-512 check stays.
