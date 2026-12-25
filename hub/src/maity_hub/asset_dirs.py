"""The dashboard's directories under `/assets/` (docs/api.md §16.11), named once.

A leaf module: `shell` serves these directories, `compression` leaves them to
`shell.AssetFiles`, which gzips them itself, and the middleware lets them choose `immutable`.
Each of them imports this without an import cycle (`shell` imports `compression`).
"""

from __future__ import annotations

# web/'s directories of scripts, stylesheets and brand files, and the vendored libraries
# (web/vendor/). Everything else in web/ (the page itself, fixtures, tools, the README,
# context/) is not served as a file.
ASSET_DIRS = frozenset({"brand", "css", "js", "vendor"})
