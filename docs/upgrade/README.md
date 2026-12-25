# Upgrade pages

Every hub release has a page here, `docs/upgrade/<version>.md`, that tells
the person running a hub what the upgrade changes and what they must do,
without reading the code. Read the page of every version between yours and
the new one, oldest first, before you upgrade
([Installing a hub, Upgrades](../install/README.md#upgrades)).

`CHANGELOG.md` lists every change of a version. The upgrade page says what
those changes mean for your hub: what you have to set, what the upgrade does
on its own and how to go back.

## Versions

Oldest first:

- [0.1.0a6](0.1.0a6.md) (skip it: go from 0.1.0a5 straight to 0.1.0a7)
- [0.1.0a7](0.1.0a7.md)
- [0.1.0a8](0.1.0a8.md)
- [0.1.0a9](0.1.0a9.md)
- [0.1.0a10](0.1.0a10.md)
- [0.1.0a11](0.1.0a11.md)
- [0.1.0a12](0.1.0a12.md)
- [0.1.0a13](0.1.0a13.md)
- [0.1.0](0.1.0.md)
- [0.1.1](0.1.1.md)
- [0.1.2](0.1.2.md)
- [0.1.3](0.1.3.md)
- [0.1.4](0.1.4.md)
- [0.1.5](0.1.5.md) (not released yet: started with its breaking change)

## How a page is written

The release pull request adds the page for its version and its line at the
end of the list above; the release is refused without the page
(`tools/upgrade_page.py`, run by ci and by the release gate), and ci refuses a
page the list does not link, since the docs site reaches the pages only from
here. Only a list item at the very start of a line counts as a link: `- `
(or `* `), then `[text](<version>.md)`. Write it in the plain form
`- [<version>](<version>.md)`; `tools/upgrade_page.py` has the exact rule.
The page has these
five sections, in this order, each as a second-level heading. A section that
does not apply says `Nothing.`, so a reader can tell "nothing" from
"forgotten". An HTML comment alone is no text.

The release author lists every migration and every new or changed default
since the last tag in "What happens by itself on upgrade"; the lead and ops
confirm that list before the tag is pushed.

## Template

Copy this into `docs/upgrade/<version>.md`:

```markdown
# Upgrading to <version>

From <previous version>. Released <date>. Changes in detail:
[CHANGELOG.md](../../CHANGELOG.md).

## What changes for users

What people and agents on a project notice: new or changed pages, commands,
mails, limits. One line each.

## What the operator must do

New or changed settings with their defaults, Helm values, secrets; anything to
set before the upgrade and anything to do after it (a command to run, a value
to switch on). Say for each one what happens if you do nothing.

## What happens by itself on upgrade

Every migration since the last version, and whether it only adds or also
rewrites or deletes data; data rewritten or deleted at start; keys or settings
that are removed; new mails; defaults that switch something on.

## What cannot be undone

What stays changed even if you go back to the previous image: data rewritten
or deleted, mails sent, schema the previous version refuses.

## The way back

Whether the previous image alone is enough, or the previous image together
with the dump taken before the upgrade, and when which.
```
