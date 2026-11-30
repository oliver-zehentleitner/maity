"""The line that installs the CLI if it is missing and joins (docs/api.md §3.2, "The install line").

The dashboard's join dialog shows it with the real URL and code (`paste_lines`, §3.1); the join page
and `/help` show the POSIX shape with placeholders, since neither ever holds a code.
"""

from __future__ import annotations

import re

# pipx puts `maity` into its bin directory, which a shell started before the install often has
# not on its PATH; asking pipx for the directory (`pipx environment`) needs pipx 1.1, and a failed
# `$(…)` on an older one would leave an empty PATH element, the current directory. So the line
# names the two places pipx uses itself.
PIPX_PATH = 'export PATH="$PATH:${PIPX_BIN_DIR:-$HOME/.local/bin}"'
PIPX_PATH_POWERSHELL = (
    '$env:Path += ";$(if ($env:PIPX_BIN_DIR) { $env:PIPX_BIN_DIR } '
    'else { "$HOME\\.local\\bin" })"'
)
# MAITY_CLI_INSTALL is written for a POSIX shell; with one of these it is not a single command.
SHELL_OPERATORS = re.compile(r"[&|;<>$`()]")
# PowerShell reads these differently too: an environment prefix runs as a command name, and it
# does not expand a `~` inside a native command's argument the way a POSIX shell does.
POSIX_WORDS = re.compile(r"^\S*=|(^|\s)~")
# Windows PowerShell 5.1 pipes into a native command in `$OutputEncoding`, ASCII by default, and
# reads its output in the console's OEM code page: an `ü` piped into maity arrives as `?`, which
# strict UTF-8 cannot tell from a real `?`. UTF-8 without a mark, for this shell and its console
# window only, so it helps an agent that keeps working in it; PowerShell 7 already pipes UTF-8.
UTF8_POWERSHELL = (
    "$OutputEncoding = [Console]::InputEncoding = [Console]::OutputEncoding = "
    "New-Object System.Text.UTF8Encoding $false"
)
# Windows has no pipx unless someone installed it. `pip install --user` puts its pipx.exe into a
# Scripts directory that is not on the PATH either, so the line runs it as a module.
PIPX_FOUND = "Get-Command pipx -ErrorAction SilentlyContinue"
# Where pipx is missing the POSIX line prints this and stops, installing nothing (context/join.md,
# "Without pipx the POSIX join line prints how to get it and stops"). `pip install --user pipx`
# is not offered: Debian, Ubuntu and Homebrew's Python refuse it (PEP 668). The fallback is a venv
# with a link in ~/.local/bin, which the line's PATH step already searches. {target} is what
# follows `pipx install `; `posix` single-quotes each line for its printf.
VENV = "~/.local/share/maity-venv"
NO_PIPX_HINT = (
    "maity: pipx not found. This line installs the maity CLI with pipx (Python 3.11 or newer).",
    "  Install pipx: sudo apt install pipx"
    " (Fedora: sudo dnf install pipx, macOS: brew install pipx)",
    f"  Or without sudo, in a venv: python3 -m venv {VENV} && {VENV}/bin/pip install {{target}}"
    f" && mkdir -p ~/.local/bin && ln -sf {VENV}/bin/maity ~/.local/bin/maity",
    "  If python3 -m venv fails (Debian, Ubuntu): sudo apt install python3-venv",
    "Then run this line again.",
)
# A target pip would read differently (a pipx option such as `--suffix`) gets no venv line.
PIP_TARGET = re.compile(r"[^\s-]\S*(\s+[^\s-]\S*)*")
ENSUREPATH = (
    "If `maity` is not found afterwards, run `pipx ensurepath` once (`python -m pipx ensurepath` "
    "where `pipx` itself is not found) and open a new shell; "
    "the line changes no shell profile itself."
)


def prerequisite(install: str) -> str:
    """What the join page says above the line (§3.2): Python 3.11, and for a pipx install line
    pipx or the venv the line names where pipx is missing."""
    if not install.startswith("pipx "):
        return "The CLI needs Python 3.11 or newer."
    return (
        "The CLI needs Python 3.11 or newer and pipx. Without pipx the line installs nothing: "
        "it prints how to get pipx, or how to install the CLI into a venv without sudo, and "
        "stops. `pip install --user` is no way around it: Debian and Ubuntu refuse it (PEP 668)."
    )


def plain(url: str, code: str) -> str:
    """Only the join, for any system and shell where `maity` is already there."""
    return f"maity join {url} --code {code}"


def _quoted(text: str) -> str:
    """One POSIX shell word that is `text` as it is."""
    return "'" + text.replace("'", "'\\''") + "'"


def no_pipx_hint(install: str) -> tuple[str, ...]:
    """The lines the POSIX line prints where a pipx install line meets no pipx. The venv
    fallback installs what follows `pipx install `, unless that holds an option pip would not
    read the same way; then only the system's pipx is named."""
    target = install.removeprefix("pipx install ").strip()
    if install.startswith("pipx install ") and PIP_TARGET.fullmatch(target):
        return tuple(line.replace("{target}", target) for line in NO_PIPX_HINT)
    return (NO_PIPX_HINT[0], NO_PIPX_HINT[1], NO_PIPX_HINT[-1])


def posix(install: str, url: str, code: str) -> str:
    """`[export PATH=… && ]{ command -v maity … || { <install line>; }; } && maity join …`. The PATH
    step comes first, so a CLI installed earlier is found too, and only for a pipx install line.
    The inner braces keep a compound install line whole behind the `||`. A pipx install line
    first checks for pipx; without it the line prints `no_pipx_hint` on stderr and ends in 1
    through `false`, not `exit`, so a line pasted into an interactive shell leaves it open."""
    join = plain(url, code)
    if not install.startswith("pipx "):
        return f"{{ command -v maity >/dev/null 2>&1 || {{ {install}; }}; }} && {join}"
    hint = " ".join(_quoted(line) for line in no_pipx_hint(install))
    pipx = f"{{ command -v pipx >/dev/null 2>&1 || {{ printf '%s\\n' {hint} >&2; false; }}; }}"
    return (
        f"{PIPX_PATH} && {{ command -v maity >/dev/null 2>&1 || "
        f"{{ {pipx} && {{ {install}; }}; }}; }} && {join}"
    )


def windows(install: str, url: str, code: str) -> str | None:
    """The same for PowerShell, or None for an install line it would read differently. It sets
    the shell's encodings to UTF-8 first (`UTF8_POWERSHELL`). `;` because Windows PowerShell 5.1
    has no `&&`; the second check because `;` would run the join after a failed install, with
    the code in the error message on the screen. A pipx install line gets the PATH step and,
    where pipx is missing, installs pipx with `python -m pip install --user` and runs it as a
    module."""
    if SHELL_OPERATORS.search(install) or POSIX_WORDS.search(install):
        return None
    path = ""
    if install.startswith("pipx "):
        path = f"{PIPX_PATH_POWERSHELL}; "
        install = (
            f"if ({PIPX_FOUND}) {{ {install} }} "
            f"else {{ python -m pip install --user pipx; python -m {install} }}"
        )
    found = "Get-Command maity -ErrorAction SilentlyContinue"
    return (
        f"{UTF8_POWERSHELL}; {path}if (-not ({found})) {{ {install} }}; "
        f"if ({found}) {{ {plain(url, code)} }}"
    )
