"""tools/lib/origin.sh: the one origin-URL parser of pr.sh, overlap.sh and coverage.sh. One table
of URLs, each read to a host, owner and repository or refused, run against the shared file."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

LIB = Path(__file__).parent / "lib" / "origin.sh"

# Prints "host owner name" or "refused: <origin_error>"; the URL is an argument, never shell text.
PROBE = 'source "$1"; if origin_parse "$2"; then echo "$repo_host $repo_owner $repo_name"; else echo "refused: $origin_error"; fi'

READ = {
    "https://github.com/acme/widget": "github.com acme widget",
    "https://github.com/acme/widget.git": "github.com acme widget",
    "https://github.com/acme/widget/": "github.com acme widget",
    "http://github.com/acme/widget": "github.com acme widget",
    "git@github.com:acme/widget.git": "github.com acme widget",
    "github.com:acme/widget": "github.com acme widget",
    "ssh://git@github.com/acme/widget.git": "github.com acme widget",
    "ssh://git@ghe.example.com:2222/acme/widget.git": "ghe.example.com acme widget",
    "https://user@GHE.example.com:8443/acme/widget": "ghe.example.com acme widget",
    "https://ghe.example.com/Acme/Widget": "ghe.example.com Acme Widget",
    "https://127.example.com/acme/widget.git": "127.example.com acme widget",
    "https://10.0.0.255/acme/widget": "10.0.0.255 acme widget",
    # A loopback proxy stands for github.com and serves the repository under /git/.
    "http://127.0.0.1:41723/git/acme/widget": "github.com acme widget",
    "http://local_proxy@127.0.0.1:9/git/acme/widget": "github.com acme widget",
    "http://127.255.255.255:9/git/acme/widget": "github.com acme widget",
    "http://LocalHost:9/git/acme/widget": "github.com acme widget",
    "http://[::1]:9/git/acme/widget": "github.com acme widget",
    # A port is one to five digits from 1 to 65535.
    "https://ghe.example.com:1/acme/widget": "ghe.example.com acme widget",
    "https://ghe.example.com:65535/acme/widget": "ghe.example.com acme widget",
    "ssh://git@ghe.example.com:022/acme/widget": "ghe.example.com acme widget",
    "http://[::1]:65535/git/acme/widget": "github.com acme widget",
}

OWNER = "cannot read an owner and a repository from origin's URL"
HOST = "cannot read a host from origin's URL"
PORT = "cannot read a port from origin's URL"
REFUSED = {
    "": OWNER,
    "widget": OWNER,
    "https://github.com/acme/widget.git?next=/other/repo": OWNER,
    "https://github.com/acme/widget.git#/other/repo": OWNER,
    "https://github.com/acme/widget/extra/other": OWNER,
    "https://github.com/acme/..": OWNER,
    "https://github.com/../..": OWNER,
    "https://github.com/acme/.": OWNER,
    "https://github.com/acme": OWNER,
    "https://github.com:443/acme": OWNER,
    "https://github.com//acme/widget": OWNER,
    "https://github.com//widget": OWNER,
    "https://github.com/ac me/widget": OWNER,
    "https://github.com/": OWNER,
    "git@github.com:acme": OWNER,
    "git@github.com:/acme/widget": OWNER,
    "git@github.com:acme/widget/other": OWNER,
    "ftp://github.com/acme/widget": OWNER,
    "file:///srv/acme/widget": OWNER,
    "/srv/acme/widget": OWNER,
    "/srv/git/acme/widgets.git": OWNER,
    # A file URL in any case is a local path, never the loopback proxy (tsk-dest4a10zfw9).
    "file://localhost/srv/git/acme/widgets.git": OWNER,
    "FILE://localhost/srv/git/acme/widgets.git": OWNER,
    "File://127.0.0.1/srv/git/acme/widgets.git": OWNER,
    "https://ghe.example.com/git/acme/widget": OWNER,  # /git/ only for the loopback proxy
    # On the loopback only the proxy's /git/ path (tsk-3jdm7gbxgtek).
    "http://127.0.0.1:9/acme/widget": OWNER,
    "http://localhost:9/gitx/acme/widget": OWNER,
    "http://[::1]:9/other/acme/widget": OWNER,
    # Digits and dots that are no IPv4 address: not the loopback, and no server (tsk-dest4a10zfw9).
    "http://127.999.999.999:9/git/acme/widget": HOST,
    "http://127.0.0.256:9/git/acme/widget": HOST,
    "https://300.1.1.1/acme/widget": HOST,
    "https://1.2.3/acme/widget": HOST,
    "https://[fe80::1]/acme/widget": HOST,
    "https://-bad.example/acme/widget": HOST,
    # A malformed port: a typo is no valid origin (tsk-hq56zjtmx55j).
    "https://ghe.example.com:84a3/acme/widget": PORT,
    "https://ghe.example.com:https/acme/widget": PORT,
    "https://ghe.example.com:/acme/widget": PORT,
    "https://ghe.example.com:65536/acme/widget": PORT,
    "https://ghe.example.com:0/acme/widget": PORT,
    "https://ghe.example.com:123456/acme/widget": PORT,
    "https://ghe.example.com:8443x/acme/widget": PORT,
    "ssh://ghe.example.com:22-/acme/widget": PORT,
    "http://[::1]:9x/git/acme/widget": PORT,
    "http://[::1]:/git/acme/widget": PORT,
    "http://[::1]:99999/git/acme/widget": PORT,
    "http://[::1]]:9/git/acme/widget": OWNER,
}


class OriginParser(unittest.TestCase):
    def parse(self, url: str) -> str:
        done = subprocess.run(
            ["bash", "-c", PROBE, "probe", str(LIB), url],
            capture_output=True,
            text=True,
            env={**os.environ, "LC_ALL": "C"},
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        return done.stdout.strip()

    def test_each_supported_form_reads_host_owner_and_repository(self) -> None:
        for url, want in READ.items():
            with self.subTest(url=url):
                self.assertEqual(self.parse(url), want)

    def test_every_other_url_is_refused_with_the_reason(self) -> None:
        for url, reason in REFUSED.items():
            with self.subTest(url=url):
                got = self.parse(url)
                shown = url.removeprefix("git@")  # a message names no userinfo
                self.assertTrue(got.startswith(f"refused: {reason} {shown}".rstrip()), got)

    def test_a_refusal_names_the_url_without_its_userinfo(self) -> None:
        cases = {
            "https://user:tok3n@github.com/acme": f"{OWNER} https://github.com/acme ",
            "ssh://tok3n@ghe.example.com:22/a/b/c": f"{OWNER} ssh://ghe.example.com:22/a/b/c ",
            "https://u:tok3n@300.1.1.1/acme/widget": f"{HOST} https://300.1.1.1/acme/widget",
            "tok3n@github.com:acme": f"{OWNER} github.com:acme ",
            "https://u:tok3n@github.com/a b/c": f"{OWNER} https://github.com/a b/c ",
        }
        for url, want in cases.items():
            with self.subTest(url=url):
                got = self.parse(url)
                self.assertIn(want, got + " ")
                self.assertNotIn("tok3n", got)


if __name__ == "__main__":
    unittest.main()
