# Contract text

## A contract text read keeps the default branch's head for 30 s, per token, repository and branch

**Id:** 90903003-d5d0-4299-a2f5-e0e660a20436
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ybc2ma72dzvq (reads stay cheap at scale), the lead's split of 2026-11-14 naming a 30 s head cache per repository and branch; docs/api.md §6.8
**Revisit when:** the contract routes resolve the head another way (a webhook that pushes it, the probe's observation), or several pods read so often that a shared cache would pay

`contract_text._head` keeps `Forge.branch` for `HEAD_AGE` (30 s), keyed by a digest of the reader's token, the repository and the branch, the newest 1024 kept per process (`bounded.put`). An answer of the forge is kept, a forge that did not answer is not. Within the 30 s a read whose text is kept too (`MAX_AGE`, 60 s, keyed by the commit) asks the forge nothing.

**Reason:** every call of the card's section and of the whole contract asked the forge for the branch first, so the forge reads grew with the viewers; with the head kept, a read the hub holds needs none. A new commit showing up to 30 s late is the price, below the text's own 60 s. Each pod keeps its own heads, which for 30 s is acceptable.

**Rejected alternatives:**
- A key of repository and branch alone: a reader whose token cannot see a repository would get its head from another reader's read and so reach the text kept for that commit, skipping the visibility check the forge read makes. The token's digest in the key keeps every answer one that its reader's own read made; an installation token minted anew each hour costs one read more.
- Keeping the head as long as the text (60 s): a new commit would show a minute late on the card.
- A shared cache in the database for several pods: a write per read for a 30 s answer.
- Checking the budget before a kept head: it would refuse a read that needs nothing from the forge.


## A read that reaches the forge costs its caller one of 20 a minute; a read the hub holds costs nothing

**Id:** fc067e70-a175-4545-99b7-836633de4660
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-v8tv4jgzseq9 ("reading the contract text is cached and limited per caller, so repeated reads cannot spend the shared forge budget"); `docs/api.md` §6.8

The routes of §6.8 build one `spend` per request (`contract_text.spent_once`) that counts one read in `contract_text.BY_CALLER` (20 a minute per member, the shared counts across replicas) and refuses with `rate_limited` and `Retry-After` when the member is over. It is passed first to the choice of the source (`Forge.for_project` -> `ForgeAccess.reader` -> `_choose`), which calls it right before the App's installation is asked for or a read is made with the owner's token, and then to `read` and `read_whole`, which call it right before the head or the text is asked of the forge. Called at most once per request, whichever of them asks first, and never while a kept choice (10 minutes), a kept head and a kept text (the 30 s and 60 s of the entry above) answer, so repeating a read costs the caller nothing. A choice the forge does not answer is kept for nothing and so is charged at every read. The kept texts are bounded too (`READS_KEPT`, 256, the oldest written dropped first); before, they were pruned by age only.

**Reason:** the forge's budget belongs to the project's source, so every member's cold read spends what the others' reads, the probe and the links need. The general limit per credential counts every read, kept or not, and a member with many contract cards could still spend the source on texts nobody kept. Counting only what reaches the forge leaves the usual use (a card page, a kept text) free.

**Rejected alternatives:**
- Counting every call of the two routes: the general limit per credential does that already, and it would charge a kept read.
- Counting in the route before the read: the route does not know whether a kept read answers, so it would charge those too.
- Counting from the head and the text only (the first version): the choice of the source asks the forge first, and an unanswered choice is repeated at every read, so a caller could spend the source's budget on choices the limit never saw (A2826).
- Keeping each file once per commit and cutting the sections from it: a card names its own path, so the bytes of up to 4 MiB per file would be kept per path for a minute; the texts kept are at most 64 KiB each.
- A limit per project: one member would then lock the others out of cold reads.

**Revisit when:** the 20 a minute turns out too low for a board of contract cards opened cold, or the forge budget gains a per-caller share of its own.
