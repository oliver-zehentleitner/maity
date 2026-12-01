"""`maity-runner`: the service that starts and stops agents on placements (docs/api.md §15).

The operator's half of the runner, its own PyPI package beside `maity`, pinned to the same
version. What the runner starts as the agents' user, in a session or on an ssh host, stays in
`maity` as `maity.runner` (cli/context/runner.md). Never reads `MAITY_STATE_DIR`: its state
directory is `hub.state_dir` in its own configuration.
"""

from maity import __version__ as __version__
