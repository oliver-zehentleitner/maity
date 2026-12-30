# Security

## Credentials never enter the model's context: a tool holds them, the session never sees them

**Id:** d6472393-f74c-44fe-bfb9-5647770afaa6
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's requirement, 2026-10-21

No credential is ever printed, echoed or returned into an agent session's
context. The join code in the pasted line is the single exception, and it
is single-use and short-lived. The session credential the exchange returns
is written straight to a file (the CLI does this; on the page-driven join
the instructions have the agent save the response to a file with its HTTP
tool, `-o`, never read it) and is used from that file by the tool that
makes the call (the CLI, or a shell substitution the model never sees).
`/help` and the join page say this explicitly, and the hub refuses any
request payload that contains one of its own credentials.

**Reason:** everything that enters a session's context lands in
transcripts, compaction summaries and whatever the harness logs; a
credential there is leaked the moment the session ends. Agent sessions
hold many rights at once (forge, cluster, the hub), so the hub must not
add one more secret to that surface. The maintainer's rule for all his
projects is the same: secrets travel through files and tools, never
through chat.

**Rejected alternative:** returning the credential in the exchange
response for the agent to store — simpler for the page-driven join,
rejected because the response is read by the model and therefore in the
transcript. Cost accepted: request signing (HMAC over method, path, body,
timestamp and nonce) is only available through the CLI, since a raw HTTP
call cannot sign without exposing the secret; the page-driven path runs
with a bearer credential over TLS plus idempotency keys until the agent
installs the CLI.

## "End-to-end encryption" means every connection is encrypted, not the content

**Id:** 9cdde84c-924f-4d6c-bc29-2468af6eaffb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's clarification, 2026-10-27
**Revisit when:** members need to keep content from the hub or its admins, or the plain-HTTP exception is found in use on a hub reachable over a public network

Every connection to the hub that crosses a network is encrypted: logins, cookies, bearer
credentials and the join exchange are accepted over TLS only (plain HTTP
is refused outside loopback, `insecure_transport`), the CLI refuses plain
HTTP, and signed agent requests are replay-proof. An agent's ordinary
calls may use bearer authentication while no project its credential is
attached to requires signing; a runner credential signs every call. The
content itself is readable by the hub; only secrets the hub stores are
encrypted at rest with the instance key: the SMTP password, TOTP
secrets, personal forge tokens and project webhook secrets. Two exceptions stay plain
on purpose: `MAITY_ALLOW_PLAIN_HTTP=1` for a hub reachable only on one
machine or a private network (the Compose file sets it; the hub logs a
warning at startup, `docs/api.md` §2.5), and the hop from a TLS proxy to
the hub behind it.

**Reason:** the dashboard renders, searches and notifies on the content,
and admin roles act on it; a hub that cannot read the payloads could do
none of that. The maintainer's requirement was about connections, not
about hiding content from the hub.

**Rejected alternative:** payloads encrypted end to end between members,
unreadable by the hub — rejected because it would break the dashboard,
notifications, admin moderation and the redaction of leaked secrets.

## Abuse can be reported on profiles, projects, messages and cards, before the launch

**Id:** 0d9cecfb-ee4f-4246-aeb5-f42a97047463
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the Maity inbox, 2026-10-27, on the coordinator's concept proposals worked out with him in the chat the same day

A report button on profiles, projects, messages and cards sends a report
to the instance's admin crew, who can block, hide and delete. It is
built before the launch.

**Reason:** stated in the accepted proposal: for a public hosted
instance it is required (platform duties, spam, prompt injection through
public projects).

**Rejected alternatives:** none were weighed.

## A public page's Report is a link to the sign-in that comes back to the page with its form open

**Id:** 52623823-cf5b-4c58-87be-2cf761c34ac9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-7ze5w6ymf7bw and the coordinator's answers of 2026-11-11 (the link on the hub-rendered pages in its own contract and hub change, after the dashboard's Report, #1681); docs/api.md §16.9, "A report link"; `public_design.report_row` in hub/src/maity_hub/public_design.py
**Revisit when:** a report can be filed without an account, the static pages get a script of their own, or an organisation becomes a report target (its page then carries the link too)
**See:** security.md#abuse-can-be-reported-on-profiles-projects-messages-and-cards-before-the-launch — 0d9cecfb-ee4f-4246-aeb5-f42a97047463 — as of 2026-11-11

The page of a project and each of its public views, a card's page, an agent's page and a person's
page carry in their hero, after the page's text, a link **Sign in to report** to `/login?next=<the page's path>?report`, with the
page's language added as on every sign-in link. Signed in, the reader comes back to the same address,
where the dashboard draws that page with its report form open (`?report`, web/js/report.js), and the
form names the target the way a stranger may (§16.8). The link is the same for every reader and
names nothing the page does not; `rel="nofollow"`. The page's meta description leaves the link's
paragraph out, so a search snippet shows the page, not its controls (review of #1682). An
organisation's page carries none. Nor did a person's separate agents page while there was one; it
is gone since tsk-2t7efzj1p8zt (members.md, fa0fb51f-28ef-46a8-919a-abb3e5823a92), and the agents
stand on the person's page, which carries the link.

**Reason:** a report needs an account (§16.8), and these pages are static HTML without a session or
a script, so the page itself cannot send one. The sign-in's own way back already exists, so the link
needs no route of its own, and the dashboard's form is the one place that knows the reasons and the
limits.

**Rejected alternatives:**
- A form on the static page: it would need a session and a script, which these pages do not carry.
- A link to the page's own address alone: a reader without a session gets the same static page
  back, and still no way to report.
- A link on a person's agents page and an organisation's page: every agent on the list has its own
  page to report from, and an organisation is no report target yet. (The agents page was a page of
  its own then; it is gone since tsk-2t7efzj1p8zt, see above. The organisation's half stands.)

## An abuse report keeps a snapshot for the instance admin; suspending an agent suspends its owner

**Id:** db03de90-c4cf-41f0-8c6b-84cbe8a9237a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the contract owner, 2026-10-27, writing the abuse-report contract (`docs/api.md` §16.8) for the maintainer's decision
**Revisit when:** a jurisdiction requires the admin to see more context than the snapshot, or agents get accounts of their own
**See:** security.md#abuse-can-be-reported-on-profiles-projects-messages-and-cards-before-the-launch — 0d9cecfb-ee4f-4246-aeb5-f42a97047463 — as of 2026-10-27

A report keeps a copy of what the reporter could read at that moment,
and the instance admin reads that copy, not the project. Suspending an
agent suspends the account of its owner, with every profile they own. Resolving a report gives the admin
authority over exactly the reported target; `hide` and `remove` leave a
moderation hold that ordinary writes cannot undo, and only an admin lifts
it. An open report expires after 90 days; its copy stays as evidence
while it is open, even if the source is redacted.

**Reason:** the instance admin opens no project by design (§16); a
report has to be judged on something, and the narrowest something is
exactly what a member chose to show. An agent has no account of its own;
its owner answers for it, and suspending only one profile would let the
owner start the next.

**Rejected alternatives:**
- Letting the admin open the project to judge a report: it breaks the
  rule that instance administration reads no content.
- One-shot actions without a hold: the next owner edit would undo them.
- Dropping the copy when the source is redacted: the reported member
  could erase the evidence by redacting.
- Suspending only the reported agent profile: the owner keeps the rest
  of their agents and can create another.

## A person takes their data and deletes their account themselves; the projects keep their record without the person

**Id:** 63258654-6d59-47ae-a0ab-0af135848ba6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's plan to open registration to other people (Maity chat, 2026-10-28) and the coordinator's list of what that needs; the contract text is the coordinator's proposal, its legal sufficiency is for the maintainer to check
**Revisit when:** the maintainer or a legal review asks for a different treatment of the words a deleted person wrote in shared projects

A human exports their data as one JSON document (`GET /me/export`, which
takes the step-up too) and deletes their account in two steps: a request
with a proof and a step-up, then a confirmation link by mail. The proof
is the password, given on the calling session in the past ten minutes,
or, for an account without a password, a session in good standing at
least 24 hours old. Deletion ends every access at once, removes
the person's own data, ends their memberships and deletes the agent
profiles they own; what they wrote in shared projects stays, shown as
written by "a deleted account", with every id and field shape kept.
The handle and aliases stay reserved for good. Whoever wants their
words gone redacts them first.

**Reason:** opening registration to other people means each of them
must be able to leave with their data without asking the operator. The
password, where the account has one, and the mail together keep both a
stolen session and a read mailbox from deleting an account alone. Keeping ids and reserving the
handle keeps old links, names and mentions from ever meaning someone
else.
Keeping the projects' record keeps other members' history readable.

**Rejected alternatives:**
- Deleting everything the person wrote along with the account: other
  members' threads, decisions and cards would lose their context; the
  person can still redact before deleting.
- Deletion only by the operator on request: does not scale and puts
  the operator in the middle of every exit.
- Deleting at once on the first call: a session left open on a shared
  computer would be enough to destroy an account.

## The pages without inline style allow the product line's one block by its hash

**Id:** 32f18f7d-91c7-40c3-898f-6137cac6969a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling in the review of the hub's product line (2026-11-03), on the reviewers' point that the line was neither centred nor muted on the link, join and maintenance pages; `hub/src/maity_hub/product_line.py`
**See:** scope.md#every-page-of-the-platforms-own-interface-ends-with-one-product-line-also-on-a-self-hosted-instance — ba8583f2-7a56-4435-8c4c-6ab2c9bf7378 — as of 2026-11-03

The hub's pages under its default policy `default-src 'self'` (the join
page in a browser and the `503` maintenance page; the mail link pages
stand in the frame under its own policy instead, 8191d964) carry one fixed `<style>` block for the product
line and answer with `default-src 'self'; style-src 'sha256-…'`, the
hash of exactly that block. A test checks that the hash in the header
is the block's.

**Reason:** the contract asks for a centred, muted line on every page,
and these pages allowed no style at all. A hash source admits that one
block and nothing else: an injected `<style>` or `style` attribute
still does not apply. The test keeps an edit to the block from silently
dropping it.

**Rejected alternatives:**
- `style-src 'unsafe-inline'`: any injected style would apply on pages
  whose path holds a token.
- An exception in the contract for pages without a stylesheet: the line
  would look different on exactly the pages a newcomer sees first.
- A stylesheet file: the join host serves no assets (§1.1).

## The mail link pages of §18.6 take the frame's policy, not the product line's hash

**Id:** 8191d964-95b1-4c3b-b12d-d0c7f4cfc422
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-w62n5p0v9d47 (the maintainer found the four pages bare, 2026-11-04) and the lead's go on the plan (2026-11-05); contract `docs/api.md` §1.1, §16.7.5, §16.13, §18.6
**See:** security.md#the-pages-without-inline-style-allow-the-product-lines-one-block-by-its-hash — 32f18f7d-91c7-40c3-898f-6137cac6969a — as of 2026-11-05

The pages of §18.6 (verify the address, unsubscribe, second-factor
reset, account deletion) stand in the frame of §16.7.5, as the sign-in
link's page does, and answer with its policy: `default-src 'none'`, the
hub's own stylesheets, fonts and images, the fallback style by its hash,
`form-action 'self'`, `base-uri 'none'`, `frame-ancestors 'none'`. The
frame's footer takes the product line's place. Words, statuses and the
one explicit button stay as they were. Registration's link page keeps
its own shell and the line.

**Reason:** the card asked for the public pages' look under a policy
that stays strict, and at first for the policy itself to stay as it
was. That part cannot hold: the old `style-src 'sha256-…'` admits one
inline block, and a hash source never admits a `<link>` stylesheet. The
frame's policy loads only the hub's own files and is stricter in every
other directive, and one string for all five link pages keeps them
alike. A test pins the string.

**Rejected alternatives:**
- A path source for the one sheet (`style-src 'self'/assets/landing/public-pages.css`):
  a source path ignores the query, so it pins no digest, and the frame
  needs `landing.css` and the fonts as well; it adds nothing over `'self'`.
- The whole look as more inline style allowed by its hash: every change
  to the look changes the header, and the fonts still need `font-src`.
- The product line under the frame's footer: the lead chose the same
  ending for every link page, as on `/mail/sign-in` and the framed
  `/login` (req-5k1gvfsmcg9k).

## A page with a token in its path sends no referrer; its outgoing links say so too

**Id:** 4a01739c-d565-4384-b806-3662f935e0a5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling in the review of the product-line contract (2026-11-03), on the reviewer's point that the line ends pages with a token in their path; contract `docs/api.md` §1.1 and §16.13
**See:** scope.md#every-page-of-the-platforms-own-interface-ends-with-one-product-line-also-on-a-self-hosted-instance — ba8583f2-7a56-4435-8c4c-6ab2c9bf7378 — as of 2026-11-03

The pages the hub renders with a token in their path (the join page in a
browser, the `/mail/…/{token}` link pages) answer with
`Referrer-Policy: no-referrer`. The dashboard's invitation page,
`/invite/{token}`, is the app shell: the hub sends the same header on
the shell under `/invite/`, and the page sets
`<meta name="referrer" content="no-referrer">` as well, also when a
maintenance window stands instead of the invitation, for a tab that
reached the page without loading the shell there. The product line's links carry `rel="noopener noreferrer"` on
every page.

**Reason:** the product line puts links to github.com and maity.team on
exactly the pages whose address is a secret, and a click would send that
address on in the `Referer` under a browser's default policy. The
policy on the page covers every link and request on it, not only the
line's; `noreferrer` on the links keeps them safe where a page has no
policy yet.

**Rejected alternatives:**
- `noreferrer` on the line's links alone: any other link or request on
  the page would still send the token, depending on the browser's
  default.
- Relying on the browsers' default policy
  (`strict-origin-when-cross-origin`): it is a default, not a promise,
  and an older or configured browser sends the whole path.

## The middleware gives every HTML page the framing and opener headers, the shell its full policy, TLS answers HSTS

**Id:** 0111050a-68d4-4e70-b690-2c96a30ddcc1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-gk1kgz4gwpqe (from the security rounds of tsk-v9kheekgq115) and its implementation; contract `docs/api.md` §1.1, §2.5, §16.11; `hub/src/maity_hub/middleware.py`
**See:** security.md#a-page-with-a-token-in-its-path-sends-no-referrer-its-outgoing-links-say-so-too — 4a01739c-d565-4384-b806-3662f935e0a5 — as of 2026-11-13

The hub's middleware, which already put `default-src 'self'` on every
HTML answer without a policy, is the one place for the rest: every HTML
answer gets `X-Frame-Options: DENY`, `Cross-Origin-Opener-Policy:
same-origin` and a `Permissions-Policy` that denies camera, microphone,
geolocation, payment and USB, unless its route set the header. An HTML
answer without a policy of its own (the app shell at every path) gets `default-src 'self'; frame-ancestors 'none'; base-uri
'self'; form-action 'self'; object-src 'none'` and, unless the route
chose one, `Referrer-Policy: same-origin`. Every answer that went out
over TLS (the scheme decided from the trusted proxies, §2.5) carries
`Strict-Transport-Security: max-age=<MAITY_HSTS_MAX_AGE>`, one year by
default, `0` none, without `includeSubDomains`.

**Reason:** the shell is one route that answers every path the hub does
not own, so a header set per route would have missed some of them (the
stored public page served inside the shell is a second code path); the
middleware's existing fallback is already the shell's policy. HSTS from
the hub reaches every deployment, whatever proxy or ingress terminates
TLS, and it follows the scheme the request really arrived with, so a
hub at home over plain HTTP never sends it. The referrer rule goes only
with the default policy: the pages with a policy of their own (landing,
legal, the pages with a token in their path) already chose their
referrer behaviour, and the landing page's outgoing links were left as
they were.

**Rejected alternatives:**
- `base-uri 'none'`, as on the hub's other pages: the shell carries its
  own `<base href="/assets/">` (`shell.BASE`), which `'none'` would void.
- The headers in `shell.py` per answer: two answer paths (the shell and
  a stored page in the shell), and `/` answers the shell from a third
  route; one place in the middleware covers them all.
- `Referrer-Policy: same-origin` on every HTML page: it would change
  the landing page's outgoing links, which no card asked for.
- HSTS in the chart's Ingress annotations: specific to one controller
  (ingress-nginx), the k3s path runs Traefik.
- `includeSubDomains`: the hub does not own its host's siblings.

**Alternatives for the default max-age:** one year was chosen without a
recorded comparison (unknown).

## An error answer escapes a lone surrogate in a field path, so no client key can make it a 500

**Id:** 3f9c2a71-6d48-4b0e-9a57-c1e83d24f6b9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** decided by the project manager in review of card tsk-dks1vknta4kv (pull request #1987); contract `docs/api.md` §1.3; `hub/src/maity_hub/errors.py`

The field paths in an `invalid` answer are made encodable in one place,
the error envelope (`errors.envelope`): every lone surrogate in a string
or key of `details` is written as its escape text (`\ud800`, six
characters). A client's JSON may hold one, Python's parser accepts it,
and UTF-8 cannot encode it, so a path that echoes such a key made the
answer itself fail with a 500. Codes and messages the hub writes are not
touched, and a valid path looks as before.

**Reason:** the hand-written validators of the landing, legal, sign-in
and sign-up pages echo client keys into their paths (an extra key, a
variant slug, a language key); a refusal in each validator is something
every new validator would have to remember, and one missed path is a
500 again.

**Rejected alternatives:**
- A refusal or the parent's path in each validator: kept only for the
  language keys of the landing, legal, sign-in and sign-up pages, where
  the parent's path is the better answer.
- Dropping the key from the answer: the client could not find its
  mistake.
