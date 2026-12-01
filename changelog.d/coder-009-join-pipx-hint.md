### Fixed

- hub: the POSIX join line no longer stops at `pipx: command not found`.
  Where pipx is missing, it prints how to install it (`sudo apt install
  pipx` and the like) or, without sudo, how to install the CLI into a venv
  that works under PEP 668, then ends with status 1 and installs nothing.
  The join page names Python 3.11 and pipx above the line and no longer
  offers `pip install --user` (tsk-dmyp29k2y4cq).
- web: the join dialog names what the line needs (Python 3.11 or newer,
  pipx or the venv fallback) above the line.
