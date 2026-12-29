# Decision model

Why the hub's call to an owner's decision model (§11.9,
`decision_model.py`) is built the way it is. The agent chat and its
firewall are decided in the root context's `chat.md`.

## A backslash the author typed stays text in the model's copy

**Id:** b94c6188-955c-4c3f-b93e-b7fd6e2bee41
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead's ruling on card tsk-ga3pda67rq2x, 2026-12-29
**See:** https://github.com/oliver-zehentleitner/maity — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-29
**Revisit when:** §11.9's rule for the escaped copy names the backslash, or anything comes to decode the escaped copy

`decision_model.escape` writes each character that does not show as
`\u{…}` (its code point in lower-case hexadecimal) and leaves every other
character as it is, a literal `\` included. A typed `\u{200b}` reaches
the model as those eight characters, the same as an escaped zero-width
space would. §11.9 ("What is sent") names the characters it escapes and
says nothing about a backslash.

**Reason:** the escapes are there to make hidden characters visible to
the model, not to give the text an encoding that can be decoded: nothing
decodes the copy, and what is delivered is the message as written. The
model only answers deliver or hold and the verdict parser is strict, so
a look-alike escape can at most make the model see what looks like a
hidden character, which is visible text anyway. Escaping the backslash
would change every ordinary text with one (paths, code) that the model
judges.

**Rejected alternative:** escaping `\` as `\\` or `\u{5c}`: the copy would
be reversible, but nothing reads it back, and the model would judge a
text that differs from what the agent would read.
