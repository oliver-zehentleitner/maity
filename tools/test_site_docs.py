"""Tests for tools/site_docs.py.

Needs `markdown` and `PyYAML` (skipped without them):
    python3 -m unittest discover -s tools -p 'test_*.py'
"""

from __future__ import annotations

import html
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_fences

try:
    import site_docs
except ImportError:  # markdown or PyYAML missing
    site_docs = None


@unittest.skipIf(site_docs is None, "markdown and PyYAML are needed")
class SiteDocsTest(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(site_docs.url_for("docs/README.md"), "/docs/")
        self.assertEqual(site_docs.url_for("docs/agents.md"), "/docs/agents/")
        self.assertEqual(site_docs.url_for("docs/install/README.md"), "/docs/install/")
        self.assertEqual(site_docs.url_for("docs/install/quickstart.md"), "/docs/install/quickstart/")
        self.assertEqual(site_docs.url_for("cli/README.md"), "/docs/cli/")

    def test_slugs_follow_github(self):
        self.assertEqual(site_docs.slugify("6.23 The Keep the Why commitment"), "623-the-keep-the-why-commitment")
        self.assertEqual(site_docs.slugify("4. <code>GET /help</code>"), "4-get-help")
        self.assertEqual(site_docs.slugify("Members and Organisation"), "members-and-organisation")

    def test_split_ignores_headings_in_code(self):
        intro, sections = site_docs.split_sections("# T\n\nintro\n\n## A\n\n```md\n## not a section\n```\n\n## B\n")
        self.assertIn("intro", intro)
        self.assertEqual([s.splitlines()[0] for s in sections], ["## A", "## B"])

    def test_duplicate_headings_are_numbered_like_github(self):
        _, toc = site_docs.render("## Example\n\n## Example\n", {})
        self.assertEqual([a for _, a, _ in toc], ["example", "example-1"])

    def test_alerts_tables_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, site = Path(tmp) / "repo", Path(tmp) / "site"
            (repo / "docs").mkdir(parents=True)
            (repo / "docs/a.md").write_text(
                "# A\n\nLead.\n\n> [!NOTE]\n> Careful.\n\n| x |\n|---|\n| 1 |\n\n"
                "[b](b.md#two) [api](api.md#2-second) [ctx](../context/index.md) [web](https://example.org)\n"
            )
            (repo / "docs/b.md").write_text("# B\n\n## One\n\n## Two\n")
            (repo / "docs/api.md").write_text("# API\n\nThe contract.\n\n## 1. First\n\ntext\n\n## 2. Second\n\ntext\n")
            (repo / "docs/nav.yml").write_text(
                "- group: G\n  pages:\n    - {src: docs/a.md, title: A}\n    - {src: docs/b.md, title: B}\n"
                "    - {src: docs/api.md, title: API, split: true}\n"
            )
            self.assertEqual(site_docs.main([str(site), "--repo", str(repo)]), 0)
            page = (site / "docs/a/index.html").read_text()
            self.assertIn('class="alert alert-note"', page)
            self.assertIn('<div class="table"><table>', page)
            self.assertIn('href="/docs/b/#two"', page)
            self.assertIn('href="/docs/api/2-second/#2-second"', page)
            self.assertIn('href="https://github.com/oliver-zehentleitner/maity/blob/main/context/index.md"', page)
            self.assertIn('href="https://example.org"', page)
            self.assertIn('<meta name="description" content="Lead.">', page)
            self.assertTrue((site / "docs/api/1-first/index.html").is_file())
            self.assertIn('href="/docs/api/1-first/"', (site / "docs/api/index.html").read_text())
            self.assertTrue((site / "docs/_assets/search.json").is_file())
            # The sitemap dates each page by its source (tools/site_sitemap.py).
            sources = json.loads((site / "docs/_assets/sources.json").read_text())
            self.assertEqual(sources["docs/a/index.html"], "docs/a.md")
            self.assertEqual(sources["docs/api/1-first/index.html"], "docs/api.md")
            self.assertEqual(len(sources), 5)
            self.assertIn('<link rel="canonical" href="https://maity.dev/docs/a/">', page)

    def test_the_canonical_link_takes_the_sitemaps_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, site = Path(tmp) / "repo", Path(tmp) / "site"
            (repo / "docs").mkdir(parents=True)
            (repo / "docs/a.md").write_text("# A\n")
            (repo / "docs/nav.yml").write_text("- group: G\n  pages:\n    - {src: docs/a.md, title: A}\n")
            args = [str(site), "--repo", str(repo), "--base", "https://docs.example.org/"]
            self.assertEqual(site_docs.main(args), 0)
            page = (site / "docs/a/index.html").read_text()
            self.assertIn('<link rel="canonical" href="https://docs.example.org/docs/a/">', page)

    def test_images_point_at_the_deployed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, site = Path(tmp) / "repo", Path(tmp) / "site"
            (repo / "docs/install").mkdir(parents=True)
            (repo / "docs/install/a.md").write_text(
                "# A\n\n![Inbox](../img/inbox.png) ![Logo](../../web/brand/maity-mark.svg) ![x](https://example.org/x.png)\n"
            )
            (repo / "docs/nav.yml").write_text("- group: G\n  pages:\n    - {src: docs/install/a.md, title: A}\n")
            self.assertEqual(site_docs.main([str(site), "--repo", str(repo)]), 0)
            page = (site / "docs/install/a/index.html").read_text()
            self.assertIn('src="/img/inbox.png"', page)
            self.assertIn('src="https://github.com/oliver-zehentleitner/maity/raw/main/web/brand/maity-mark.svg"', page)
            self.assertIn('src="https://example.org/x.png"', page)

    def test_image_query_and_single_quoted_html_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, site = Path(tmp) / "repo", Path(tmp) / "site"
            (repo / "docs/install").mkdir(parents=True)
            (repo / "docs/install/a.md").write_text(
                "# A\n\n![Q](../img/x.png?redirect=/../../outside.png)\n\n"
                "<img src='../img/y.png' alt=\"y\">\n"
            )
            (repo / "docs/nav.yml").write_text("- group: G\n  pages:\n    - {src: docs/install/a.md, title: A}\n")
            self.assertEqual(site_docs.main([str(site), "--repo", str(repo)]), 0)
            page = (site / "docs/install/a/index.html").read_text()
            self.assertIn('src="/img/x.png?redirect=/../../outside.png"', page)
            self.assertIn('src="/img/y.png"', page)

    def test_a_src_inside_an_alt_text_is_not_the_images_src(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, site = Path(tmp) / "repo", Path(tmp) / "site"
            (repo / "docs/install").mkdir(parents=True)
            (repo / "docs/install/a.md").write_text(
                "# A\n\n![a src='evil.png'](../img/real.png)\n\n"
                "<img alt=\"see src='alt.png'\" src=\"../img/after.png\">\n"
            )
            (repo / "docs/nav.yml").write_text("- group: G\n  pages:\n    - {src: docs/install/a.md, title: A}\n")
            self.assertEqual(site_docs.main([str(site), "--repo", str(repo)]), 0)
            page = (site / "docs/install/a/index.html").read_text()
            self.assertIn('src="/img/real.png"', page)
            self.assertIn('src="/img/after.png"', page)
            self.assertIn('alt="a src=\'evil.png\'" src="/img/real.png"', page)
            self.assertIn('alt="see src=\'alt.png\'" src="/img/after.png"', page)


    def test_the_real_nav_builds_and_hides_section_14(self):
        repo = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(site_docs.main([tmp, "--repo", str(repo)]), 0)
            out = Path(tmp) / "docs"
            self.assertTrue((out / "api" / "index.html").is_file())
            self.assertFalse(list((out / "api").glob("14-*")))
            self.assertNotIn("/docs/api/14-", (out / "_assets" / "search.json").read_text("utf-8"))
            self.assertIn('href="/docs/api/', (out / "cli" / "index.html").read_text("utf-8"))

    def blocks(self, body: str) -> list[tuple[str, str]]:
        """Every `pre` block of a rendered body: its language and its text."""
        found = re.findall(r'<pre><code(?: class="language-([^"]*)")?>(.*?)</code></pre>', body, flags=re.S)
        return [(lang, html.unescape(code)) for lang, code in found]

    def inline_code(self, body: str) -> list[str]:
        """The text of every `code` that is not a block's."""
        prose = re.sub(r"<pre>.*?</pre>", "", body, flags=re.S)
        return [html.unescape(code) for code in re.findall(r"<code[^>]*>(.*?)</code>", prose, flags=re.S)]

    def test_a_fence_indented_under_a_list_item_is_one_block(self):
        # docs.js gives a Copy button to a `pre` only, and fenced_code reads a fence only at
        # the start of a line: one indented under a list item was inline code that started
        # with its language. site_fences.py moves it to the line start before rendering.
        fence = "```"
        text = (
            "# T\n\n1. Install:\n\n"
            f"   {fence}sh\n   sudo apt install pipx\n   {fence}\n\n"
            "   Then the file:\n\n"
            f"   {fence}toml\n   [limits]\n   projects = [\n     \"you/demo\",\n   ]\n\n   max_agents = 4\n   {fence}\n\n"
            "2. Check it with `maity check`.\n\n"
            f"- A bullet:\n\n  {fence}sh\n  a <b> & c\n  {fence}\n\n"
            f"- Nested:\n  1. deeper:\n     {fence}\n     plain\n     {fence}\n\n"
            f"At the line start:\n\n{fence}sh\ncontrol\n{fence}\n"
        )
        body, _ = site_docs.render(text, {})
        self.assertEqual(
            self.blocks(body),
            [
                ("sh", "sudo apt install pipx\n"),
                ("toml", '[limits]\nprojects = [\n  "you/demo",\n]\n\nmax_agents = 4\n'),
                ("sh", "a <b> & c\n"),
                ("", "plain\n"),
                ("sh", "control\n"),
            ],
        )
        self.assertEqual(body.count("<pre"), 5)
        self.assertEqual(self.inline_code(body), ["maity check"])
        self.assertNotIn("```", body)
        # The steps around the blocks are still there, the second with its own number.
        self.assertIn("Then the file:", body)
        self.assertRegex(body, r'<ol start="2">\s*<li>')

    def test_the_runner_guides_pairing_commands_are_blocks_of_their_own(self):
        # The guide's fences stand under its numbered steps, as GitHub reads them. Each of
        # these commands is the whole text of one block (A3245, tsk-ms1274h5yezf).
        repo = Path(__file__).resolve().parent.parent
        source = (repo / "docs/runners.md").read_text(encoding="utf-8")
        body, _ = site_docs.render(source, {})
        blocks = self.blocks(body)
        texts = [code.removesuffix("\n") for _, code in blocks]
        for command in (
            "sudo apt install tmux socat bubblewrap git pipx",
            "printf '%s\\n' '<code>' | sudo maity-runner install 'https://<hub>/r/<token>' --code-file -",
            "sudo systemctl restart maity-runner",
            "systemctl status maity-runner",
            "journalctl -u maity-runner",
            "sudo journalctl -u maity-runner --no-pager",
            "pipx install maity-runner && pipx install maity",
            "printf '%s\\n' '<code>' | maity-runner pair 'https://<hub>/r/<token>' --code-file -",
            "maity-runner check",
            "maity-runner serve",
            "caffeinate -i maity-runner serve",
        ):
            self.assertIn(command, texts)
        # The language is kept, and so is what the code indents itself.
        self.assertIn(("toml", '[limits]\nprojects = ["you/demo"]\nrepositories = ["github.com/you/*"]\n\n[harness.claude-code]\nmodes = ["interactive", "supervised"]\n'), blocks)
        self.assertIn(("", "abi <abi/4.0>,\ninclude <tunables/global>\n\nprofile agy /real/path/to/agy flags=(unconfined) {\n  userns,\n}\n"), blocks)
        # Every fence of the source, most of them under a list item, is the whole text of a
        # block with its language: none is left as inline code.
        fences = re.findall(r"^[ ]*```", source, flags=re.M)
        written = re.findall(r"^(```)(\w*)\n(.*?)^\1$", site_fences.dedent_fences(source), flags=re.M | re.S)
        self.assertEqual(len(fences), 2 * len(written))
        self.assertGreaterEqual(len(re.findall(r"^[ ]+```", source, flags=re.M)), 40)
        for lang, code in {(lang, code) for _, lang, code in written}:
            want = sum(1 for _, a, b in written if (a, b) == (lang, code))
            self.assertGreaterEqual(blocks.count((lang, code)), want, code)
        # The fault showed as a `code` in the text that started with the fence's language
        # and a line break.
        self.assertEqual([code for code in self.inline_code(body) if re.match(r"(?:sh|toml)?[ ]*\n", code)], [])

    def test_the_install_guides_text_after_a_block_is_prose(self):
        # Reviews A3252 and A3253: fenced_code sets a block apart with a blank line on each
        # side, so the step's text after a moved block started anew at five columns and was
        # an indented code block, backticks and all, with a Copy button. It moves with it.
        repo = Path(__file__).resolve().parent.parent
        body, _ = site_docs.render((repo / "docs/install/README.md").read_text(encoding="utf-8"), {})
        blocks = self.blocks(body)
        prose = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<pre>.*?</pre>", "", body, flags=re.S)))
        for sentence in (
            "kubectl port-forward is not pod traffic and arrives on loopback",
            "Check from outside that the public address no longer reaches the hub",
            "Then check that the public address answers.",
        ):
            self.assertEqual([code for _, code in blocks if sentence.removeprefix("kubectl port-forward ") in code], [], sentence)
            self.assertIn(sentence, prose)
        self.assertEqual([code for _, code in blocks if "`kubectl port-forward`" in code], [])
        self.assertIn("<code>kubectl port-forward</code> is not pod traffic", body)
        self.assertRegex(body, r"<p>\s*<code>kubectl port-forward</code> is not pod traffic")
        self.assertRegex(body, r"<p>\s*Then check that the public address answers\.")
        # The four blocks of the restore and the roles steps are blocks, each once.
        for start in (
            "sh -eu -c '\n  ctx=$1\n  k() { kubectl --context \"$ctx\" -n maity \"$@\"; }\n  want=",
            "sh -eu -c '\n  ctx=$1 f=hub-ingress-rules.json\n  k() { kubectl --context \"$ctx\" -n maity \"$@\"; }\n  rules() {",
            "(umask 077; for v in MAITY_DB_OWNER_PASSWORD MAITY_DB_APP_PASSWORD; do\n   printf ",
        ):
            self.assertTrue([1 for lang, code in blocks if lang == "sh" and code.startswith(start)], start)

    def test_no_page_shows_text_after_a_block_as_code(self):
        repo = Path(__file__).resolve().parent.parent
        nav = site_docs.yaml.safe_load((repo / "docs/nav.yml").read_text(encoding="utf-8"))
        for src in [entry["src"] for group in nav for entry in group["pages"] if "src" in entry]:
            with self.subTest(src=src):
                body, _ = site_docs.render((repo / src).read_text(encoding="utf-8"), {})
                for _, code in self.blocks(body):
                    self.assertNotIn("`kubectl port-forward` is not pod traffic", code)
                    self.assertNotIn("Then check that the public address answers.", code)

    def test_a_fence_left_open_in_one_step_leaves_the_next_steps_block_alone(self):
        fence = "```"
        body, _ = site_docs.render(f"1. One:\n\n   {fence}sh\n   first\n\n2. Two:\n\n   {fence}sh\n   second\n   {fence}\n\n3. Three\n", {})
        self.assertEqual(self.blocks(body), [("sh", "second\n")])
        self.assertRegex(body, r'<ol start="2">\s*<li>\s*(?:<p>)?Two:')
        self.assertRegex(body, r'<ol start="3">\s*<li>\s*(?:<p>)?Three')

    def test_a_code_sample_that_shows_a_fence_leaves_the_next_command_its_block(self):
        # Closure review of A3252: a fence line shown in an indented code sample took the
        # closing line of the step's real block, and the command rendered as inline code
        # with no `pre` to copy from.
        fence = "```"
        sample = f"1. Step\n\n       {fence}sh\n       literal text\n\n   prose\n"
        body, _ = site_docs.render(f"{sample}\n   {fence}sh\n   echo next\n   {fence}\n", {})
        self.assertEqual([code for lang, code in self.blocks(body) if lang], ["echo next\n"])
        self.assertEqual([lang for lang, code in self.blocks(body) if lang], ["sh"])
        self.assertEqual([code for code in self.inline_code(body) if "echo next" in code], [])
        # The sample itself renders as Markdown alone renders it.
        plain = site_docs.markdown.markdown(sample, extensions=site_docs.EXTENSIONS, output_format="html")
        self.assertIn(plain, body)

    def test_an_open_fence_at_the_line_start_is_read_as_without_the_pass(self):
        # Review A3253: a block moved under an open fence closed that fence, and the block's
        # body left the code as raw HTML. Such a page renders as Markdown alone renders it.
        fence = "```"
        text = f"{fence}sh\nleft open\n\n- item\n\n  {fence}\n  <script>alert(1)</script>\n  {fence}\n"
        self.assertEqual(site_fences.dedent_fences(text), text)
        body, _ = site_docs.render(text, {})
        self.assertEqual(body, site_docs.markdown.markdown(text, extensions=site_docs.EXTENSIONS, output_format="html"))

    def test_the_other_pages_fences_under_list_items_are_blocks(self):
        repo = Path(__file__).resolve().parent.parent
        for src, lang, start in (
            ("docs/getting-started.md", "sh", "python3 -m venv ~/.local/share/maity-venv && "),
            ("docs/install/quickstart.md", "sh", "python3 -m venv ~/.local/share/maity-venv && "),
            ("docs/install/README.md", "sh", "MAITY_DATABASE_URL=sqlite:////srv/maity/maity-hub.db\n"),
            ("docs/install/README.md", "sh", "sh -eu -c '\n  ctx=$1\n  k() { kubectl --context \"$ctx\" -n maity \"$@\"; }\n"),
            ("docs/install/README.md", "sh", "(umask 077; for v in MAITY_DB_OWNER_PASSWORD MAITY_DB_APP_PASSWORD; do\n   printf "),
            ("docs/api.md", "markdown", "Imported from https://github.com/oliver-zehentleitner/maity/issues/41\n"),
        ):
            with self.subTest(src=src, start=start):
                body, _ = site_docs.render((repo / src).read_text(encoding="utf-8"), {})
                self.assertTrue([1 for found, code in self.blocks(body) if found == lang and code.startswith(start)])


if __name__ == "__main__":
    unittest.main()
