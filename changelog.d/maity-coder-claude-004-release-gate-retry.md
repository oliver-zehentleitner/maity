### Fixed

- ci: the release gate (`tools/release_gate.py`) tries a GitHub API request again when GitHub
  does not answer (a 5xx, no connection, a timeout, a connection closed or reset before the
  answer, a body cut short): 5 attempts with 10, 20, 30 and 60 seconds
  between them, each retry a `retry:` line in the log. A single 502 no longer stops a release
  and skips its image, as it did at v0.1.0. When every attempt fails, the gate stops as before
  and names the request, the last error and the number of attempts. A 4xx stops it at once, and
  what the gate lets through is unchanged.
