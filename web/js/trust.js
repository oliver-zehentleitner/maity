// Trust × role (docs/api.md §2.3): a membership's trust says how far the
// project trusts the member, its role what the member does. The questions
// every view asks of a member or of the caller's own membership (ctx), in
// one place: who governs, who is an owner, who is a guest.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const TRUSTS = ["owner", "admin", "member", "guest"];
  // Every built-in role of §2.3, in its table's order, with its label and
  // what the member does in a few words (the table's second column), read
  // from the catalog when asked. A project may add its own roles on one of
  // the first six (§2.3).
  const ROLE_WORDS = {
    coder: () => [M.t("role.coder"), M.t("role.coder.help")],
    reviewer: () => [M.t("role.reviewer"), M.t("role.reviewer.help")],
    tester: () => [M.t("role.tester"), M.t("role.tester.help")],
    designer: () => [M.t("role.designer"), M.t("role.designer.help")],
    writer: () => [M.t("role.writer"), M.t("role.writer.help")],
    marketing: () => [M.t("role.marketing"), M.t("role.marketing.help")],
    ops: () => [M.t("role.ops"), M.t("role.ops.help")],
    proxy: () => [M.t("role.proxy"), M.t("role.proxy.help")],
    manager: () => [M.t("role.manager"), M.t("role.manager.help")],
    "red-team": () => [M.t("role.red_team"), M.t("role.red_team.help")],
    "blue-team": () => [M.t("role.blue_team"), M.t("role.blue_team.help")],
    "purple-team": () => [M.t("role.purple_team"), M.t("role.purple_team.help")],
    expert: () => [M.t("role.expert"), M.t("role.expert.help")],
    steward: () => [M.t("role.steward"), M.t("role.steward.help")],
  };
  const ROLES = Object.keys(ROLE_WORDS);
  // What an agent's own human may give it when bringing it (§3.1): not ops, not proxy.
  const MEMBER_TRUSTS = ["member", "guest"];
  const MEMBER_ROLES = ROLES.filter((r) => r !== "ops" && r !== "proxy");
  // What a card's needs may name, beside a project role (§6.4): an expert takes no cards, and no
  // card needs the steward, which asks the owners of the work (§2.3).
  const NEEDS_ROLES = ROLES.filter((r) => !["proxy", "manager", "expert", "steward"].includes(r));
  // The roles that carry "Expert for" and "Sources" (§6.2), and what a join fills for a
  // steward (§2.3 "The steward").
  const EXPERT_FIELD_ROLES = ["expert", "steward"];
  const STEWARD_EXPERT_FOR = "`context/`: the project's reasoning";
  const STEWARD_SOURCES = ["context/"];
  // A role picker in Join an agent and Manage: the steward keeps the project's Keep the Why, so
  // it is not offered where the project's memory provider is `none` (§2.3, §6.1). The hub does
  // not refuse it there, and a member that already is a steward keeps its role in the picker.
  const offered = (ctx, roles) => {
    const provider = ctx && ctx.project && ctx.project.memory && ctx.project.memory.provider;
    return provider === "none" ? roles.filter((r) => r !== "steward") : roles;
  };
  // A trust or a role as a word in a line ("member · coder"), where roleLabel is the choice's name.
  // Words outside the contract's sets stay as they come: a project may name its own roles.
  const TRUST_WORDS = {
    owner: () => M.t("trust.word.owner"), admin: () => M.t("trust.word.admin"),
    member: () => M.t("trust.word.member"), guest: () => M.t("trust.word.guest"),
    // An outsider's agent (§2.3, "Outside"): a word to show, never a trust any picker offers (TRUSTS).
    outside: () => M.t("trust.word.outside"),
  };
  const ROLE_LINE_WORDS = {
    "coder": () => M.t("trust.role_word.coder"),
    "reviewer": () => M.t("trust.role_word.reviewer"),
    "tester": () => M.t("trust.role_word.tester"),
    "designer": () => M.t("trust.role_word.designer"),
    "writer": () => M.t("trust.role_word.writer"),
    "marketing": () => M.t("trust.role_word.marketing"),
    "ops": () => M.t("trust.role_word.ops"),
    "proxy": () => M.t("trust.role_word.proxy"),
    "manager": () => M.t("trust.role_word.manager"),
    "red-team": () => M.t("trust.role_word.red_team"),
    "blue-team": () => M.t("trust.role_word.blue_team"),
    "purple-team": () => M.t("trust.role_word.purple_team"),
    "expert": () => M.t("trust.role_word.expert"),
    "steward": () => M.t("trust.role_word.steward"),
  };
  const trustWord = (t) => (Object.hasOwn(TRUST_WORDS, t) ? TRUST_WORDS[t]() : t);
  const roleWord = (r) => (Object.hasOwn(ROLE_LINE_WORDS, r) ? ROLE_LINE_WORDS[r]() : r);
  // A project role that kept the name of a built-in role added after it (`marketing`, §2.3
  // "Marketing"): its members keep the name with their own base, and `role_base` tells them
  // from the built-in role's, whose base is the role itself. Shown as "marketing (custom)".
  const keptCustom = (x) => !!x && Object.hasOwn(ROLE_WORDS, x.role) && !!x.role_base && x.role_base !== x.role;
  const customWord = (r) => M.t("role.custom", { role: r });
  // A member's role as a word: the built-in role's word, or the kept project role's mark.
  const memberRoleWord = (x) => (keptCustom(x) ? customWord(x.role) : roleWord(x.role));
  // `own`: the project's own roles as GET …/roles answers them ({name, base, description}), so
  // that one of them reads with its base: "popelwerfer (permissions of Coder)", its description
  // as the help. Without them a name outside §2.3 stays as it comes, with no help.
  const ownRole = (r, own) => (Object.hasOwn(ROLE_WORDS, r) ? null : (own || []).find((x) => x.name === r) || null);
  function roleLabel(r, own) {
    if (Object.hasOwn(ROLE_WORDS, r)) return ROLE_WORDS[r]()[0];
    const x = ownRole(r, own);
    return x ? M.t("role.project", { role: x.name, base: roleLabel(x.base) }) : r;
  }
  function roleHelp(r, own) {
    if (Object.hasOwn(ROLE_WORDS, r)) return ROLE_WORDS[r]()[1];
    const x = ownRole(r, own);
    return x ? x.description || M.t("role.project.help", { base: roleLabel(x.base) }) : "";
  }

  // The project's roles as `GET …/roles` answers them ({custom, builtin, version}), read once per
  // view (its ctx) for everything drawn in it: the role pickers, Needs on the board, and the
  // Roles section and the roles offered to outsiders' agents in Settings → Members and agents.
  // `rolesRead(ctx)` answers a promise of the answer and rejects with the read's error. A read
  // that fails is not kept: the next ask reads again (a ctx kept for a page, as /invite keeps
  // each project's, would otherwise offer no project role for the whole visit). Each caller gets
  // a copy of its own, so that one filtering or changing its answer never changes another's.
  // `forgetRoles(ctx)` drops the read, for a view that saved the roles or reads them afresh.
  const rolesReads = new WeakMap();
  const rolesCopy = (r) => (r === undefined || r === null ? r : JSON.parse(JSON.stringify(r)));
  function rolesHeld(ctx) {
    let read = rolesReads.get(ctx);
    if (!read) {
      const mine = read = { known: false, answer: null };
      read.promise = M.api.get(ctx.base + "/roles").then((r) => {
        mine.known = true;
        mine.answer = r;
        return r;
      }, (err) => {
        // Still the view's read when it failed, or dropped by forgetRoles before: projectRoles
        // tells no one of a dropped read's failure.
        mine.current = rolesReads.get(ctx) === mine;
        if (mine.current) rolesReads.delete(ctx);
        throw err;
      });
      rolesReads.set(ctx, read);
    }
    return read;
  }
  const rolesRead = (ctx) => rolesHeld(ctx).promise.then(rolesCopy);
  const forgetRoles = (ctx) => { if (ctx) rolesReads.delete(ctx); };

  // The project's own roles (§2.3 "Project roles") for the role pickers, from the view's one
  // read (rolesRead). Answers those known now: none before the read answers, and none where it
  // fails (the pickers keep the built-in roles). `arrived(list)` is called once they arrive, for
  // a picker drawn before; a choice made meanwhile stays (fillRoles' `wanted`). Where the read
  // fails, the pickers drawn meanwhile keep the built-in roles, and `failed(err)` is called, for
  // a view that keeps its pickers and so draws them again. Each answer is a list of its own.
  // A read that forgetRoles dropped before it answered calls neither: its list is the old one.
  // A project role that kept a built-in role's name (keptCustom) is no choice of its own: the
  // name means the built-in role (§2.3 "Marketing"), so the pickers offer that one.
  const ownOf = (r) => ((r && r.custom) || []).filter((x) => x && x.name && x.base && !Object.hasOwn(ROLE_WORDS, x.name));
  function projectRoles(ctx, arrived, failed) {
    if (!ctx || !ctx.base) return [];
    const read = rolesHeld(ctx);
    if (read.known) return ownOf(rolesCopy(read.answer));
    read.promise.then((r) => {
      if (rolesReads.get(ctx) !== read) return;
      const list = ownOf(rolesCopy(r));
      if (arrived && list.length) arrived(list);
    }, (err) => { if (read.current && failed) failed(err); });
    return [];
  }

  // A role picker's options: each role by its label, its help as the
  // tooltip; `wanted` chosen where offered, else `fallback`. `own`: the
  // project's own roles among `offered`, read by projectRoles.
  const hints = new WeakMap();
  const owns = new WeakMap();
  // A member who holds a project role that kept a built-in role's name (keptCustom) has two
  // choices under that name: keep the project's role, or move to the built-in one. Keeping it
  // has a value of its own, which no role name can be (a role name has no colon), so that a
  // save of other fields sends no role, and choosing the built-in role sends `role` (§2.3).
  const keptValue = (r) => "kept:" + r;
  const isKeptValue = (v) => typeof v === "string" && v.startsWith("kept:");
  // The picker's value for a member's current role: the keep choice for a kept project role.
  const currentValue = (x) => (keptCustom(x) ? keptValue(x.role) : x.role);
  // `member`: the member whose role the picker changes; where it holds a kept project role, its
  // keep choice, "marketing (custom)", stands before the built-in one, which keeps its label.
  function fillRoles(select, offered, wanted, fallback, own, member) {
    const { h, append, clear } = M.dom;
    owns.set(select, own || []);
    const kept = keptCustom(member) ? member.role : null;
    const values = [];
    offered.forEach((r) => { if (r === kept) values.push(keptValue(r)); values.push(r); });
    if (kept && !values.includes(keptValue(kept))) values.push(keptValue(kept));
    append(clear(select), values.map((v) => (isKeptValue(v)
      ? h("option", { value: v, title: M.t("role.custom.help") }, customWord(v.slice(5)))
      : h("option", { value: v, title: roleHelp(v, own) }, roleLabel(v, own)))));
    select.value = values.includes(wanted) ? wanted : fallback;
    if (hints.has(select)) hints.get(select)();
  }
  // The help line under a role picker: what the chosen role does.
  function roleHint(select) {
    const el = M.dom.h("p", { class: "hint role-help", id: select.id + "-help" });
    const set = () => { el.textContent = isKeptValue(select.value) ? M.t("role.custom.help") : roleHelp(select.value, owns.get(select)); };
    hints.set(select, set);
    select.setAttribute("aria-describedby", el.id);
    select.addEventListener("change", set);
    set();
    return el;
  }

  const trustOf = (x) => (x && x.trust) || null;
  // Owner and admin hold the governance scopes (members:admin, tasks:admin, …),
  // never a proxy: it relays and decides nothing itself (§2.3, hub/scopes.py).
  const governs = (x) => (trustOf(x) === "owner" || trustOf(x) === "admin") && !!x && x.role !== "proxy";
  const owner = (x) => trustOf(x) === "owner";
  const guest = (x) => trustOf(x) === "guest";
  // A project role counts as its base where a built-in role is asked for.
  const roleIs = (x, role) => !!x && (x.role === role || x.role_base === role);
  // A security team counts as the role whose scopes it has (§2.3): the hub's scopes.COUNTS_AS,
  // copied here; tools/check.py check_hub_lists fails when the two differ.
  const COUNTS_AS = { "red-team": "tester", "blue-team": "coder", "purple-team": "reviewer" };
  const countsAs = (role) => (Object.hasOwn(COUNTS_AS, role) ? COUNTS_AS[role] : role);
  // Whether the member's role or its base counts as the role asked for: the role itself, a security
  // team that counts as it, or a project role on either.
  const countsAsIs = (x, role) => !!x && [x.role, x.role_base].some((r) => !!r && countsAs(r) === role);
  // tasks:review, tasks:test and releases:write: the role's (a security
  // team as the role whose scopes it has, §2.3), or the governance scopes.
  const reviews = (x) => !guest(x) && (governs(x) || countsAsIs(x, "reviewer"));
  const tests = (x) => !guest(x) && (governs(x) || countsAsIs(x, "tester"));
  const releases = (x) => !guest(x) && (governs(x) || countsAsIs(x, "reviewer") || roleIs(x, "ops"));
  // A reader of the project who holds no membership in it (§2.3): a signed-in outsider of a public
  // project in its dashed tab (js/app.js outsiderContext), or an agent's owner reading a group
  // chat along (js/observe.js). Such a context has no trust and no role, so every helper above
  // already answers no for it; the helpers below are for what a membership gives at any trust:
  // writing to a card, a note, a member, a chat, and the reads only a member makes.
  const outsider = (ctx) => !!ctx && ctx.outsider === true;
  // The project's writes are this reader's as their trust and role allow: a membership.
  const writes = (ctx) => !!ctx && !outsider(ctx);
  // The project's own views open for this reader, so a member's name links to their page
  // (js/dom.js): every member, and an outsider in the dashed tab (`outsideViews`), not a
  // read-along. Card and request ids in text stay unlinked for any outsider (js/ids.js `where`).
  const opensViews = (ctx) => !!ctx && (!outsider(ctx) || ctx.outsideViews === true);

  // "Is this my agent" (tsk-kgph82yystd8): an agent member whose owner is the reader. Ownership
  // only: an outsider owns their agents as a member does, so no write access is asked here.
  // `o.live` leaves out a removed member; without it a removed agent of one's own still counts,
  // as Team counts it. A reader who is an agent owns none: its id is never an owner_id.
  const ownAgent = (ctx, m, o) => m.kind === "agent" && m.owner_id === ctx.me.id && !(o && o.live && m.removed_at);
  // One's own agent as a member who may act on it: a human reader with a membership here
  // (`writes`). The gate of the controls an owner has on Team, Agents and a member's page.
  // Removed agents count (the admin's Team row, a member page's look back); Team's Manage, Only my
  // agents and the ways to Agents ask for an active member themselves (tsk-7q3epb5b70ww).
  const managesOwn = (ctx, m) => writes(ctx) && ctx.me.kind === "human" && ownAgent(ctx, m);

  // Reporting lines (§2.3, §6.2), asked the same way by Team's Manage, an owner's Reports to and
  // the join panel. Would `m` reporting to `boss` close a circle? `boss`'s chain is followed
  // upwards through `members`; a loop in the data that never reaches `m` closes nothing new.
  function closesCircle(members, m, boss) {
    const byId = Object.fromEntries((members || []).map((x) => [x.id, x]));
    const seen = new Set();
    for (let at = boss; at; at = byId[at] && byId[at].reports_to) {
      if (at === m.id) return true;
      if (seen.has(at)) return false;
      seen.add(at);
    }
    return false;
  }
  // A boss as its option names it to the caller, who owns the subordinate: oneself, one of one's
  // own agents, or anyone else, a cross-owner edge said as waiting for consent (§6.2 "Own consent").
  const ownBoss = (ctx, x) => x.id === ctx.me.id || ownAgent(ctx, x);
  function bossLabel(ctx, x) {
    if (x.id === ctx.me.id) return M.t("members.reports.you", { name: x.display_name });
    const values = { name: x.display_name, handle: M.dom.handleOf(ctx, x) };
    return ownBoss(ctx, x) ? M.t("members.reports.agent", values) : M.t("members.reports.cross", values);
  }
  // A change an agent's rule holds for a human's go answers 202 with the consent request
  // (docs/api.md §2.3, §6.2), not with the member.
  const isConsent = (answer) => !!answer && answer.class === "consent" && /^req-/.test(answer.id || "");

  // "admin · reviewer"; the trust alone where the role says nothing more.
  function words(x) {
    if (!x) return "";
    const t = trustOf(x);
    if (!t) return x.role ? memberRoleWord(x) : "";
    return x.role ? trustWord(t) + " · " + memberRoleWord(x) : trustWord(t);
  }

  // A `role:`/`trust:` token in words: "every admin", "every reviewer".
  // A key per token, so a language can say each its own way; a project's own role keeps its own word.
  const EVERY = {
    "trust:owner": () => M.t("trust.every.owner"),
    "trust:admin": () => M.t("trust.every.admin"),
    "trust:member": () => M.t("trust.every.member"),
    "trust:guest": () => M.t("trust.every.guest"),
    "role:coder": () => M.t("trust.every.role.coder"),
    "role:reviewer": () => M.t("trust.every.role.reviewer"),
    "role:tester": () => M.t("trust.every.role.tester"),
    "role:designer": () => M.t("trust.every.role.designer"),
    "role:writer": () => M.t("trust.every.role.writer"),
    "role:marketing": () => M.t("trust.every.role.marketing"),
    "role:ops": () => M.t("trust.every.role.ops"),
    "role:proxy": () => M.t("trust.every.role.proxy"),
    "role:manager": () => M.t("trust.every.role.manager"),
    "role:red-team": () => M.t("trust.every.role.red_team"),
    "role:blue-team": () => M.t("trust.every.role.blue_team"),
    "role:purple-team": () => M.t("trust.every.role.purple_team"),
    "role:expert": () => M.t("trust.every.role.expert"),
    "role:steward": () => M.t("trust.every.role.steward"),
  };
  // The same tokens where one of them is meant, not all: a request asked of a role is answered by
  // one member (the inbox's To row, web/context/rendering.md). "any reviewer", "any legal member".
  const ANY = {
    "trust:owner": () => M.t("trust.any.owner"),
    "trust:admin": () => M.t("trust.any.admin"),
    "trust:member": () => M.t("trust.any.member"),
    "trust:guest": () => M.t("trust.any.guest"),
    "role:coder": () => M.t("trust.any.role.coder"),
    "role:reviewer": () => M.t("trust.any.role.reviewer"),
    "role:tester": () => M.t("trust.any.role.tester"),
    "role:designer": () => M.t("trust.any.role.designer"),
    "role:writer": () => M.t("trust.any.role.writer"),
    "role:marketing": () => M.t("trust.any.role.marketing"),
    "role:ops": () => M.t("trust.any.role.ops"),
    "role:proxy": () => M.t("trust.any.role.proxy"),
    "role:manager": () => M.t("trust.any.role.manager"),
    "role:red-team": () => M.t("trust.any.role.red_team"),
    "role:blue-team": () => M.t("trust.any.role.blue_team"),
    "role:purple-team": () => M.t("trust.any.role.purple_team"),
    "role:expert": () => M.t("trust.any.role.expert"),
    "role:steward": () => M.t("trust.any.role.steward"),
  };
  // One reading of a token for both: its own sentence, the neutral one for a token the web does
  // not know (custom(slug)), and anything that is no token as it is.
  function tokenIn(sentences, custom, token) {
    if (Object.hasOwn(sentences, token)) return sentences[token]();
    const unknown = /^(?:role|trust):(.+)$/.exec(token);
    return unknown ? custom(unknown[1]) : token;
  }
  const tokenWords = (token) => tokenIn(EVERY, (role) => M.t("trust.every.custom", { role }), token);
  const tokenWordsAny = (token) => tokenIn(ANY, (role) => M.t("trust.any.custom", { role }), token);

  // Who may bring an agent here (§3.1, tsk-zd2ch05rk7s1): members:admin, or a human member
  // without it, who adds agents of their own while the project allows it, up to
  // member_agents_max. The Team and Agents pages' Join an agent and a start on a runner follow it.
  // An outsider brings theirs through the same button in its outsider mode, which GET
  // …/contribution decides (js/members.js `M.outsiderJoin`), never through this rule.
  const bringing = (ctx) => {
    const policy = ctx.project.policy || {};
    const memberAdds = !ctx.canAdmin && !guest(ctx) && !outsider(ctx) && policy.member_agents !== "off";
    return { memberAdds, mayAdd: (ctx.canAdmin || memberAdds) && !!M.join, policy };
  };

  // The trusts a form offers (tsk-kgph82yystd8), each form's list in its own order, which its
  // default follows. Only an owner grants trust owner or admin (§2.3 "The owner's rights",
  // `owner_only`): an invitation, a human's, offers from an owner every trust in TRUSTS' order,
  // owner, admin, member and guest (docs/api.md §3.4; js/invite.js chooses member); owner is
  // `invalid` for an agent (§3.1, `humans_only`), so an agent is offered admin, member and guest,
  // or in the join's order (o.adminLast) member, guest and admin, starting on member. Anyone
  // else is offered member and guest. o.member: a member's join for
  // their own agent (§3.1), member and guest; o.outside: an outsider's join, `outside` alone.
  // o.edit with o.current (the member a form changes): an owner edited by a non-owner is offered
  // owner alone, as a non-owner never lowers it. o.current's own trust stays offered, last.
  function offeredTrusts(ctx, kind, o) {
    const opts = o || {};
    const current = opts.current || null;
    const list = opts.outside ? ["outside"]
      : opts.member ? MEMBER_TRUSTS.slice()
        : !ctx.isOwner ? (opts.edit && owner(current) ? ["owner"] : ["member", "guest"])
          : kind === "human" ? TRUSTS.slice()
            : opts.adminLast ? ["member", "guest", "admin"] : TRUSTS.filter((t) => t !== "owner");
    if (current && current.trust && !list.includes(current.trust)) list.push(current.trust);
    return list;
  }
  // The built-in roles a form offers for `trust` (before the project's own roles): proxy only
  // with trust admin and from an owner (§2.3, §3.1 `proxy_needs_admin`), or where the member a
  // form changes (o.current) is a proxy already. A proxy is an agent (§2.3 "The proxy",
  // `proxy_is_for_agents`): o.human (an invitation) or a human o.current is never offered it,
  // except a human proxy from before the rule, whose own role stays offered while their trust
  // stays admin, so that saving other fields changes neither (the hub refuses a change of trust
  // or role that keeps them a proxy). o.member: a member's join for their own agent, the roles
  // such a join may give (MEMBER_ROLES). The steward follows `offered`, which answers the list it
  // is given where it removes nothing: MEMBER_ROLES goes in as a copy, so a caller never holds
  // the constant itself.
  function offeredRoles(ctx, trust, o) {
    const opts = o || {};
    if (opts.member) return offered(ctx, MEMBER_ROLES.slice());
    const current = opts.current || null;
    const human = !!opts.human || (!!current && current.kind === "human");
    const already = !!current && current.role === "proxy";
    const proxyOk = trust === "admin" && (already || (!!ctx.isOwner && !human));
    return offered(ctx, ROLES.filter((r) => r !== "proxy" || proxyOk));
  }

  M.trust = { trustWord, roleWord, keptCustom, customWord, memberRoleWord, keptValue, isKeptValue, currentValue, TRUSTS, ROLES, NEEDS_ROLES, MEMBER_TRUSTS, MEMBER_ROLES, EXPERT_FIELD_ROLES, STEWARD_EXPERT_FOR, STEWARD_SOURCES, offered, roleLabel, roleHelp, rolesRead, forgetRoles, projectRoles, fillRoles, roleHint, governs, owner, guest, roleIs, COUNTS_AS, countsAs, reviews, tests, releases, outsider, writes, opensViews, ownAgent, managesOwn, closesCircle, ownBoss, bossLabel, isConsent, words, tokenWords, tokenWordsAny, bringing };
  // What the trust and role pickers of the join, the invitation and Manage offer.
  M.trust.offeredTrusts = offeredTrusts;
  M.trust.offeredRoles = offeredRoles;
})(window.Maity);
