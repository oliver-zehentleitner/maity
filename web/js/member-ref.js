// A member as the views name them: the handle a member goes by in a project, a member as a link
// or a chip, the stored mentions of a text, a silent agent and a dormant instance, a member's
// `manages` in words. Moved out of js/dom.js, which keeps the element builder (tsk-0911am9f8bre).
// M.memberRefs holds them; M.dom keeps the same names for the views that read them there
// (web/context/rendering.md, "The member helpers left dom.js; M.dom keeps their names").
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, formatTime } = M.dom;

  // Whether `said` is "@" + one of the member's aliases (§6.24), or the long form
  // "@<owner>/<handle>" where the handle part is the member's handle or an alias and
  // the owner part is the owner's current handle (the first half of the member's global
  // name) or one of the owner's aliases, when the owner is among the member views the
  // context knows. The stored mention says who is meant; this only says that the typed
  // name was one of theirs.
  function aliasSaid(ctx, x, said, suffix) {
    const m = ctx && ctx.memberById ? ctx.memberById[x.member_id] : null;
    if (!m || !said.startsWith("@") || (suffix && !said.endsWith(suffix))) return false;
    const typed = said.slice(1, suffix ? said.length - suffix.length : said.length);
    const slash = typed.indexOf("/");
    if (slash < 0) return (m.aliases || []).indexOf(typed) >= 0;
    if ([m.handle].concat(m.aliases || []).indexOf(typed.slice(slash + 1)) < 0) return false;
    const owner = typed.slice(0, slash);
    const named = ctx.memberById[m.owner_id];
    if (!owner) return false;  // "@/handle" names no owner
    return owner === String(m.name || "").split("/")[0] || (!!named && (named.aliases || []).indexOf(owner) >= 0);
  }

  // The stored mentions of a text (docs/api.md §8.6) that stand where they
  // say: offsets and lengths count code points; only the stored ones for
  // this field count, and only where the text there is "@" + the stored
  // handle (or the long @owner/handle, or an alias the members in `ctx` know,
  // §6.24), with an instance's #id after it; nothing the writer typed becomes
  // a member link. js/markdown.js draws them as links.
  // A stored @all (`group: "all"`, a group chat's) is highlighted where the
  // text says exactly "@all", and links to nobody; a literal @all with no
  // stored entry stays text.
  function mentionSpans(text, mentions, field, ctx) {
    const chars = Array.from(String(text || ""));
    const out = [];
    let from = 0;
    (mentions || [])
      .filter((x) => x && x.field === field && Number.isInteger(x.offset) && Number.isInteger(x.length) && x.length > 1)
      .sort((a, b) => a.offset - b.offset)
      .forEach((x) => {
        if (x.offset < from || x.offset + x.length > chars.length) return;
        const said = chars.slice(x.offset, x.offset + x.length).join("");
        if (x.group === "all") {
          if (said !== "@all") return;
          out.push({ offset: x.offset, length: x.length, said, member_id: null, instance: null, group: "all" });
          from = x.offset + x.length;
          return;
        }
        if (x.group) return;  // a group this dashboard does not know: text
        const suffix = x.instance ? "#" + x.instance : "";
        if (said !== "@" + x.handle + suffix && !(x.name && said === "@" + x.name + suffix) && !aliasSaid(ctx, x, said, suffix)) return;
        out.push({ offset: x.offset, length: x.length, said, member_id: x.member_id, instance: x.instance || null });
        from = x.offset + x.length;
      });
    return out;
  }

  // The handle a member goes by in a project (docs/api.md §6.3): the short
  // one, or an agent's global name (owner/handle) where two members of the
  // project share the short one. A human has no long form and keeps the
  // short one ("a human comes first", §8.6). `members`: the project's list.
  const sharedOf = new WeakMap();
  function sharedHandles(members) {
    const list = members || [];
    if (!sharedOf.has(list)) {
      const count = {};
      list.forEach((m) => { if (m && m.handle) count[m.handle] = (count[m.handle] || 0) + 1; });
      sharedOf.set(list, new Set(Object.keys(count).filter((k) => count[k] > 1)));
    }
    return sharedOf.get(list);
  }
  function handleIn(members, m) {
    if (!m || !m.handle) return null;
    return m.kind === "agent" && m.name && sharedHandles(members).has(m.handle) ? m.name : m.handle;
  }
  const handleOf = (ctx, m) => handleIn(ctx && ctx.members, m);

  // The hub's refusal of a short handle two agents share (§8.6
  // ambiguous_mention), in words with the long forms it names; null for
  // any other error.
  function ambiguousMention(err) {
    const fields = M.dom.invalidFields(err);
    if (!fields || !Object.values(fields).includes("ambiguous_mention")) return null;
    const named = (err.details && err.details.mentions) || {};
    // One sentence per handle; the long forms joined as the catalog's language says "or".
    const or = new Intl.ListFormat(M.i18n.language, { type: "disjunction" });
    const parts = Object.keys(named).map((handle) => M.t("mention.ambiguous", { handle: "@" + handle, count: named[handle].length,
      names: or.format(named[handle].map((n) => "@" + n)) }));
    return { message: (parts.length ? parts.join("; ") : M.t("mention.ambiguous_unnamed")) + "." };
  }

  // A name as the views draw it beside other text (tsk-4t267a0r0272): without the bidi controls (the marks LRM, RLM
  // and ALM, the embeddings and overrides U+202A to U+202E, the isolates U+2066 to U+2069), which would turn the text
  // around it. The hub refuses them in a name; this covers a name stored before that, or read from another project.
  // The name is drawn in a <bdi> (isolated), so its own direction never reaches what stands beside it.
  const BIDI_CONTROLS = /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g;
  const bareName = (name) => String(name == null ? "" : name).replace(BIDI_CONTROLS, "");
  const isolated = (name) => h("bdi", null, bareName(name));

  // A member as every view names them: always a way to their view in the
  // project (the maintainer's rule: a member is always clickable), the full
  // name as tooltip. `who` is a member id or a reference carrying
  // {member_id or id, display_name, handle}. opts.text: what it says (the
  // display name by default; "handle" for @handle); opts.avatar: a picture
  // of that size before it. A member the project does not list (removed,
  // outside), or a view read from outside the project, gets plain text.
  // opts.instance: the agent instance that wrote or did it (§6.17), its id
  // or {instance, harness, model}; the agent is then named
  // <handle>#<id> (owner/handle#id where two agents share the handle),
  // the #id muted with the session's harness and model as its tooltip, so
  // two instances of one agent read apart. A human has no instances.
  // The handle and the #id are two links (the maintainer, tsk-bczgjkfpw1wg):
  // the member's page, and the same page's Sessions with that instance.
  function memberRef(ctx, who, opts) {
    const o = opts || {};
    const id = typeof who === "string" ? who : who && (who.member_id || who.id);
    const m = id && ctx.memberById ? ctx.memberById[id] : null;
    const name = bareName((m && m.display_name) || (who && who.display_name) || (id && ctx.nameOf ? ctx.nameOf(id) : id) || "—");
    const handle = (m && handleOf(ctx, m)) || (who && who.handle);
    const inst = instanceOf(o.instance);
    const agent = !(m && m.kind === "human") && !(who && who.kind === "human");
    // Without a handle (a reference read across projects carries none) the
    // name stands before the #id: the instance is said all the same.
    // A member's page opens for a member and for an outsider in the dashed tab, not read along (/observe).
    const linkable = !!m && opensViews(ctx) && typeof ctx.link === "function";
    const suffix = inst && agent
      ? (linkable
        ? h("a", { class: "member-instance muted", href: instanceHref(ctx, id, inst.id), title: instanceTitle(inst) }, "#" + inst.id)
        : h("span", { class: "member-instance muted", title: instanceTitle(inst) }, "#" + inst.id))
      : null;
    const label = suffix && handle ? (o.text === "handle" ? "@" : "") + handle
      : o.text === "handle" ? (handle ? "@" + handle : name) : (o.text || name);
    const shown = isolated(label);
    const pic = o.avatar && m && M.avatar ? M.avatar(m, o.avatar) : null;
    const ref = !linkable
      ? h("span", { class: "member-ref plain", title: name }, pic, shown)
      : h("a", { class: "member-ref", href: ctx.link("team", id), title: name, "data-member": id }, pic, shown);
    // The #id is a link of its own beside the handle's, never inside it.
    return suffix ? h("span", { class: "member-ref-instance" }, ref, suffix) : ref;
  }
  // Whether the project's views open for this reader (js/trust.js `opensViews`), so a name links
  // into them. Every page that draws a member reference loads trust.js (index.html).
  const opensViews = (ctx) => M.trust.opensViews(ctx);
  // Where an instance's #id leads: its member's page, Sessions, with it chosen.
  const instanceHref = (ctx, memberId, instanceId) => ctx.link("team", memberId, "sessions", instanceId);
  // Where a member's Chat leads, one rule for Team's rows and a member's page (tsk-3jt5w07yskb6):
  // one's own agent's direct chat, anyone else a group chat with them chosen (§9.2), offered as
  // the Chat list offers one (js/chat.js): only where group chats are loaded, not in a closed
  // project (`archived`, the hub's one closed state), not for a human guest (§2.3). None for
  // oneself, a removed member, an agent reading, or an outsider (whose own agent's direct chat is
  // on the Chat tab, not on a row).
  function chatHref(ctx, m) {
    if (m.id === ctx.me.id || m.removed_at || ctx.me.kind !== "human" || !M.trust.writes(ctx)) return null;
    if (m.kind === "agent" && m.owner_id === ctx.me.id) return ctx.link("chat", m.id);
    const groupOk = !!M.groupChat && !M.trust.guest(ctx) && ctx.project.state !== "archived";
    return groupOk ? ctx.link("chat", "new") + "?with=" + encodeURIComponent(m.id) : null;
  }
  // An instance id (§6.17) as js/mentions.js writes its letters once; read when called, as that file loads after this one.
  function instanceOf(x) {
    const src = typeof x === "string" ? { instance: x } : x;
    const iid = src && src.instance;
    return typeof iid === "string" && M.mentionPattern.INSTANCE.test(iid) ? { id: iid, harness: src.harness, model: src.model } : null;
  }
  function instanceTitle(inst) {
    const said = [inst.harness, inst.model].filter((x) => typeof x === "string" && x);
    return M.t("member.instance", { id: inst.id }) + (said.length ? " · " + said.join(" · ") : "");
  }

  // A member as a chip (the designer's handover on the overview, #6484):
  // a pill linking to their Members row, the avatar round for a human and
  // rounded square for an agent, a presence dot on it, then @handle; the
  // full name, trust and role, kind and presence in its tooltip and accessible name.
  // A member the project does not list is the same chip without a link.
  const PRESENCE_WORDS = {
    online: () => M.t("chat.presence.online"), away: () => M.t("chat.presence.away"), offline: () => M.t("chat.presence.offline"),
    paused: () => M.t("chat.presence.paused"), revoked: () => M.t("chat.presence.revoked"),
  };
  const KIND_WORDS = { agent: () => M.t("chat.who.agent"), human: () => M.t("chat.who.human") };
  function memberChip(ctx, who) {
    const id = typeof who === "string" ? who : who && (who.member_id || who.id);
    const m = (id && ctx.memberById && ctx.memberById[id]) || (typeof who === "object" ? who : null) || { id };
    const handle = handleOf(ctx, m) || m.handle || id;
    // An outsider reads no presence (§2.3): where none came, no dot and no presence word, never
    // "offline" (a read-along's own agents, /observe, still carry theirs).
    const outside = M.trust.outsider(ctx);
    const presence = m.presence || (outside ? null : "offline");
    const said = [bareName(m.display_name) || handle, M.trust.words(m),Object.hasOwn(KIND_WORDS, m.kind) ? KIND_WORDS[m.kind]() : m.kind,
      presence ? (Object.hasOwn(PRESENCE_WORDS, presence) ? PRESENCE_WORDS[presence]() : presence) : null].filter(Boolean).join(" · ");
    const face = [
      h("span", { class: "chip-avatar " + (m.kind === "agent" ? "agent" : "human") }, M.avatar ? M.avatar(m, 22) : null,
        presence ? h("span", { class: "chip-dot presence-" + presence, "aria-hidden": "true" }) : null),
      h("span", { class: "chip-handle" }, "@" + handle),
    ];
    const linkable = ctx.memberById && ctx.memberById[id] && opensViews(ctx) && typeof ctx.link === "function";
    return linkable
      ? h("a", { class: "member-chip", href: ctx.link("team", id), title: said, "aria-label": said, "data-member": id }, face)
      : h("span", { class: "member-chip plain", title: said }, face);
  }

  const isSilentAgent = (member) => !!member && member.kind === "agent"
    && ["away", "offline", "paused", "revoked"].includes(member.presence);

  // "silent since 22:40" only for today in the shown zone; an older moment carries its date
  // ("silent since Nov 25, 2026, 22:40"), since a time alone reads as today (tsk-5t6heqsahmfv).
  function silentSince(member, warn) {
    if (!isSilentAgent(member)) return null;
    const date = member.last_seen_at && new Date(member.last_seen_at);
    const known = date && !Number.isNaN(date.getTime());
    const today = known && M.fmt.day(date) === M.fmt.day(new Date(Date.now()));
    const text = known ? M.t("member.silent_since", { time: today ? M.fmt.time(date) : M.fmt.dateTime(date) })
      : M.t("member.silent_unknown");
    return h("span", { class: "member-silence " + (warn ? "flag-inline" : "muted"),
      title: known ? M.t("member.last_call", { time: formatTime(member.last_seen_at) }) : M.t("member.no_last_call") }, text);
  }

  // A dormant instance (§6.17): kept with its session, woken only by its own
  // address, so it is always said with that address.
  const dormantOf = (m) => ((m && m.instances) || []).filter((i) => !i.revoked_at && i.dormant);
  const dormantNote = (ctx, m, inst) => M.t("instance.dormant", { address: "@" + (handleOf(ctx, m) || m.handle || m.id) + "#" + inst.id });

  // `manages` of a member (§6.2), one of its halves (`direct` or `total`) as one line:
  // "leads 4 members · 9 instances (6 online, 1 dormant)". Dormant is a part of online,
  // never added to it; null when nobody is below.
  const managesText = (manages, half) => {
    const c = manages && manages[half];
    if (!c || !c.members) return null;
    // An outsider's `manages` holds `members` and `instances` alone (§2.3, routes/members.py
    // OUTSIDE_COUNT_KEYS): no "(… online)" then, rather than a count the hub did not send.
    const live = typeof c.online === "number"
      ? " (" + [M.t("manages.online", { count: c.online }), c.dormant ? M.t("manages.dormant", { count: c.dormant }) : null].filter(Boolean).join(", ") + ")" : "";
    return [M.t("manages.members", { count: c.members }), c.instances ? M.t("manages.instances", { count: c.instances }) + live : null].filter(Boolean).join(" · ");
  };

  M.memberRefs = { bareName, isolated, handleOf, handleIn, ambiguousMention, isSilentAgent, silentSince, dormantOf, dormantNote, managesText, memberRef, instanceHref, chatHref, memberChip, mentionSpans };
  // The names the views read on M.dom since before the split, kept there.
  Object.assign(M.dom, M.memberRefs);
})(window.Maity);
