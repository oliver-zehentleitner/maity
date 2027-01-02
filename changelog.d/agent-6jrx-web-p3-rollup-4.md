### Fixed

- web: the second factor's mail link no longer asks a notifications head
  at boot that it then drops, as the second factor's own address already
  does.
- web: a header row that left the page is no longer watched for its size
  once the browser reports it, not only when the next header is drawn.
- web: a runner's re-pair as a service says what its start and its check
  do there, instead of the first pairing's words about installing the
  tools and logging them in.
- docs: the runner's install on Debian 12 and Ubuntu 24.04 installs
  `python3-venv` before it makes the virtual environment, and step 8 says
  that `install` already ran a first check before the logins.
