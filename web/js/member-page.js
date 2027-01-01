// A member's page (/<owner>/<slug>/team/<id>[/<tab>], the designer's
// handover #6484, the read-only cut of the coordinator, 2026-10-30): a
// breadcrumb back to Members, a header — the 64 px avatar with its presence,
// the name and @handle, pills for trust and role, whose agent it is, whom it
// reports to and its areas, one line of presence, harness, model and the
// cards it holds, Chat where one may — and tabs: Activity, Cards, Briefing,
// Sessions & credentials (Briefing only for an admin and the agent's owner, §6.2).
// Every action stays where it is done (#643): the
// Actions menu only leads there, Manage on Team for an admin, Manage on
// Agents for the agent's owner.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo, formatTime } = M.dom;
  // Each tab: its key and its name, read from the catalog when drawn.
  const TABS = [["activity", () => M.t("memberpage.tab.activity")], ["cards", () => M.t("memberpage.tab.cards")],
    ["briefing", () => M.t("memberpage.tab.briefing")], ["sessions", () => M.t("memberpage.tab.sessions")],
    ["calendar", () => M.t("memberpage.tab.calendar")]];
  // The Activity tab lists at most this many of the member's events, newest
  // first, from the hub's latest WINDOW events.
  const ACTIVITY_SHOWN = 50;
  const PAGE = 200;
  // How far back the Activity reads, said when cut: a window of the hub's
  // event numbers (`seq` counts across every project, §8.3), so it holds
  // fewer of this project's events the busier the rest of the hub is; the
  // hub has no reading backwards by project, and no filter by actor. The
  // message listing (§8.8) holds only messages, so it is no way round.
  const WINDOW = 5000;
  const MAX_PAGES = Math.ceil(WINDOW / PAGE) + 1;

  // The project's events within the hub's latest WINDOW numbers, oldest
  // first, those `keep` takes; null when the page was left, and loud on a
  // cursor that does not move.
  async function recentEvents(ctx, keep, stillHere) {
    const head = (await M.api.get(ctx.base + "/events?after=latest&wait=0")).cursor;
    const start = Math.max(0, head - WINDOW);
    const kept = [];
    let after = start;
    for (let n = 0; n < MAX_PAGES; n++) {
      if (!stillHere()) return null;
      const page = await M.api.get(ctx.base + "/events?after=" + after + "&wait=0&limit=" + PAGE);
      kept.push(...page.items.filter(keep));
      if (page.items.length < PAGE) return { kept, cut: start > 0 };
      const next = page.items[page.items.length - 1].seq;
      if (!(next > after)) throw new Error(M.t("memberpage.activity.cursor_stuck", { after: String(after) }));
      after = next;
    }
    return { kept, cut: true };
  }
  // An event in words: its kind, and the card or message it is about.
  const KIND_WORDS = {
    task_created: () => M.t("memberpage.kind.task_created"), task_claimed: () => M.t("memberpage.kind.task_claimed"),
    task_released: () => M.t("memberpage.kind.task_released"), task_updated: () => M.t("memberpage.kind.task_updated"),
    task_reported: () => M.t("memberpage.kind.task_reported"), request_created: () => M.t("memberpage.kind.request_created"),
    request_answered: () => M.t("memberpage.kind.request_answered"), message: () => M.t("memberpage.kind.message"),
    member_joined: () => M.t("memberpage.kind.member_joined"), member_updated: () => M.t("memberpage.kind.member_updated"),
    // A card's restricted text, or the set, changed (§6.4): never the text, never its length.
    restricted_changed: () => M.t("memberpage.kind.restricted_changed"),
  };

  // An outsider of a public project (docs/api.md §2.3) manages nothing in it, an agent of their own included.
  // Team's rule (js/members.js `ownAgent`), one helper: a removed agent of one's own still counts
  // here for a look back (its Briefing tab, its credentials). The Actions menu's way to Agents asks
  // for a member still active too: Agents lists active agents only (tsk-7q3epb5b70ww).
  const ownAgentOf = (ctx, m) => M.trust.managesOwn(ctx, m);

  // The instance that speaks for the member now: the online one, else the newest.
  function currentInstance(m) {
    const live = (m.instances || []).filter((i) => !i.revoked_at);
    return live.find((i) => i.presence === "online") || live.slice().sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0] || null;
  }

  function pill(text, cls) { return h("span", { class: "pill member-pill" + (cls ? " " + cls : "") }, text); }

  // A harness or a model is a name and reads as it comes; "unknown" is the word a session
  // reports when it has no name for either, and is said through the catalog (tsk-sx4vcn1184r9).
  const runtimeName = (value) => (value === "unknown" ? M.t("memberpage.runtime.unknown") : value);

  function header(ctx, m, held) {
    const inst = currentInstance(m);
    // A human has a presence too (§5.3); an agent's pause shows instead of it.
    const presence = m.paused ? "paused" : m.presence || null;
    const line = [presence ? M.presence.word(presence) : null,
      // When the agent last delivered, next to its presence (§6.2, "Last delivered").
      M.presence.delivered.shown(m) ? M.presence.delivered.text(m.last_delivered) : null,
      m.kind === "agent" ? runtimeName((inst && inst.harness) || m.harness) : null,
      m.kind === "agent" ? runtimeName((inst && inst.model) || m.model) : null,
      held === null ? null : M.t("memberpage.holds", { count: held })].filter(Boolean).join(" · ");
    // Who is below, from the hub's `manages` (§6.2): the direct reports, and the whole branch
    // when it reaches further.
    const direct = M.dom.managesText(m.manages, "direct");
    const total = direct && m.manages.total.members > m.manages.direct.members ? M.dom.managesText(m.manages, "total") : null;
    const owner = m.kind === "agent" && m.owner_id ? M.dom.memberRef(ctx, m.owner ? Object.assign({ member_id: m.owner_id }, m.owner) : m.owner_id) : null;
    const pills = [pill(M.trust.words(m)),
      owner ? h("span", { class: "pill member-pill" }, M.tn("memberpage.agent_of", { owner })) : null,
      m.reports_to ? h("span", { class: "pill member-pill" }, M.tn("memberpage.reports_to", { boss: M.dom.memberRef(ctx, m.reports_to) })) : null,
      (m.areas || []).length ? pill(M.t("memberpage.areas", { areas: m.areas.join(", ") })) : null,
      // What an expert or a steward answers about and the paths it learned (§2.3, §6.2).
      M.trust.EXPERT_FIELD_ROLES.includes(m.role) && m.expert_for ? pill(M.t("members.expert.for", { topic: m.expert_for })) : null,
      M.trust.EXPERT_FIELD_ROLES.includes(m.role) && (m.expert_sources || []).length ? pill(M.t("memberpage.expert_sources", { sources: m.expert_sources.join(", ") })) : null,
      m.paused ? pill(M.t("memberpage.paused"), "member-pill-paused") : null];
    // Chat: one's own agent's direct chat, anyone else a group chat with them chosen (§9.2), by
    // the rule Team's rows use too (M.dom.chatHref).
    const chat = M.dom.chatHref(ctx, m);
    // Actions lead to where each one is done (#643): nothing is done here.
    const actions = [];
    if (ctx.canAdmin && m.id !== ctx.me.id) actions.push({ label: M.t("memberpage.manage_members"), href: ctx.link("team") + "?manage=" + encodeURIComponent(m.id) });
    if (ownAgentOf(ctx, m) && !m.removed_at) actions.push({ label: M.t("memberpage.manage_agents"), href: ctx.link("agents", m.id) });
    const menu = actions.length ? M.menuButton({
      label: M.t("memberpage.actions.label", { name: m.display_name }),
      face: [M.t("memberpage.actions"), h("span", { "aria-hidden": "true" }, " ▾")],
      items: () => actions,
    }) : null;
    if (menu) menu.el.className = "menu-box member-actions-menu";
    const availability = M.availabilityNodes ? M.availabilityNodes(ctx, m) : null;
    // Report this person or agent to the instance's admins (§16.8, tsk-7ze5w6ymf7bw), by the member id
    // the project's read gives; not oneself, and from a human (the dashboard's reader). An outsider
    // is a stranger to the hub there ("The id a stranger sends"): an agent by its global name
    // `<owner>/<handle>` (it is named on this public project's page, so the hub finds it), a person
    // by their handle, which the hub takes while their own page is served and answers not_found
    // otherwise; the form says that answer in words of its own (`report.not_found.person`).
    const outside = M.trust.outsider(ctx);
    const reportId = !outside ? m.id : m.kind === "agent" ? m.name : m.handle;
    // That not_found, for a person, in words a stranger understands rather than its code (seq 201952).
    const notFound = outside && m.kind !== "agent" ? () => M.t("report.not_found.person") : null;
    const reporting = M.report && ctx.me.kind === "human" && m.id !== ctx.me.id && reportId
      ? M.report.control({ type: "profile", id: reportId }, m.kind === "agent" ? "agent" : "person", notFound ? { notFound } : undefined) : null;
    const heading = h("h2", { id: "member-heading", tabindex: "-1" }, m.display_name, " ", h("span", { class: "mono muted" }, "@" + M.dom.handleOf(ctx, m)));
    const el = h("div", { class: "member-head" },
      h("div", { class: "member-head-face" }, M.avatar(m, 64),
        presence ? h("span", { class: "dot member-head-dot " + presence, "aria-hidden": "true" }) : null),
      h("div", { class: "member-head-text" },
        heading,
        h("p", { class: "member-pills" }, pills),
        line ? h("p", { class: "muted member-line" }, line) : null,
        direct ? h("p", { class: "muted member-manages" }, direct) : null,
        total ? h("p", { class: "muted member-manages" }, M.t("manages.total", { text: total })) : null, availability),
      h("div", { class: "member-head-actions" },
        chat ? h("a", { class: "button primary member-chat", href: chat }, M.t("members.chat")) : null,
        menu ? menu.el : null, reporting ? reporting.button : null));
    return { el, heading, reportSlot: reporting ? reporting.slot : null };
  }

  // Activity: what the member did among the project's latest events.
  async function activity(ctx, m, box) {
    append(box, h("p", { class: "muted" }, M.t("memberpage.reading")));
    let items, cut;
    try {
      // The hub has no filter by actor (§8.3): the window is read and filtered here.
      const here = M.route.current().path;
      const read = await recentEvents(ctx, (e) => e.actor && e.actor.member_id === m.id && !e.redacted, () => M.route.current().path === here);
      if (!read) return;
      items = read.kept.slice(-ACTIVITY_SHOWN).reverse();
      cut = read.cut;
    } catch (err) {
      append(clear(box), h("p", { class: "send-status failed" }, M.t("memberpage.activity.failed", { reason: err.message })));
      return;
    }
    append(clear(box), h("p", { class: "hint" }, cut ? M.t("memberpage.activity.hint_cut", { count: WINDOW }) : M.t("memberpage.activity.hint")),
      items.length
        ? h("ul", { class: "member-activity" }, items.map((e) => {
          const subject = e.subject && e.subject.type === "task" ? h("a", { href: ctx.link("tasks", e.subject.id) }, h("span", { class: "mono" }, e.subject.id)) : null;
          const body = e.kind === "message" && e.payload && e.payload.type !== "chat" && e.payload.body ? String(e.payload.body).slice(0, 280) : null;
          return h("li", { "data-seq": String(e.seq) },
            h("span", null, Object.hasOwn(KIND_WORDS, e.kind) ? KIND_WORDS[e.kind]() : e.kind.replace(/_/g, " ")), subject ? [" ", subject] : null,
            h("span", { class: "muted" }, " · " + formatAgo(e.at)), body ? h("p", { class: "pre muted" }, body) : null);
        }))
        : h("p", { class: "muted" }, M.t("memberpage.activity.none")));
  }

  // Cards: those they hold, then those assigned to them; each opens on the board.
  async function cards(ctx, m, box) {
    append(box, h("p", { class: "muted" }, M.t("memberpage.reading")));
    let held, assigned;
    try {
      [held, assigned] = await Promise.all([
        M.api.getAll(ctx.base + "/tasks?holder=" + encodeURIComponent(m.id)),
        M.api.getAll(ctx.base + "/tasks?assigned_to=" + encodeURIComponent(m.id)),
      ]);
    } catch (err) {
      append(clear(box), h("p", { class: "send-status failed" }, M.t("memberpage.cards.failed", { reason: err.message })));
      return;
    }
    const seen = new Set();
    const list = (items, title) => {
      const rows = items.filter((c) => !seen.has(c.id) && seen.add(c.id));
      return [h("h3", null, title(rows.length)), rows.length
        ? h("ul", { class: "member-cards" }, rows.map((c) => h("li", null,
          h("a", { href: ctx.link("tasks", c.id) }, h("span", { class: "mono" }, c.id), " ", c.title),
          h("span", { class: "muted" }, " · " + M.boardEdit.columnName(String(c.status))))))
        : h("p", { class: "muted" }, M.t("memberpage.cards.none"))];
    };
    append(clear(box), list(held.items || [], (count) => M.t("memberpage.cards.holds", { count })),
      list(assigned.items || [], (count) => M.t("memberpage.cards.assigned", { count })));
  }

  // Who reads an agent's briefing (§6.2): an admin in the member view, its
  // owner through the versions; nobody else, so nobody else gets the tab.
  const readsBriefing = (ctx, m) => m.kind === "agent" && (ctx.canAdmin || ownAgentOf(ctx, m));

  // Briefing: read here; it is edited in the agent's Manage row.
  async function briefing(ctx, m, box) {
    let text = m.briefing, by = m.briefing_by, version = m.briefing_version;
    if (!ctx.canAdmin) {
      // The owner without members:admin: the newest version (GET …/briefings).
      try {
        const latest = ((await M.api.get(ctx.base + "/members/" + encodeURIComponent(m.id) + "/briefings")).items || [])[0] || null;
        text = latest ? latest.text : null; by = latest ? latest.by : null; version = latest ? latest.version : null;
      } catch (err) {
        append(box, h("p", { class: "send-status failed" }, M.t("memberpage.briefing.failed", { reason: err.message })));
        return;
      }
    }
    append(box, text
      ? h("div", { class: "md member-briefing" }, M.markdown(text, M.ids.where(ctx)))
      : h("p", { class: "muted" }, M.t("memberpage.briefing.none")),
    by ? h("p", { class: "muted" }, M.t("memberpage.briefing.by", { handle: by.handle || by.id }), version ? [" · ", M.t("memberpage.briefing.version", { version: String(version) })] : null) : null);
  }

  // Sessions & credentials: the instances with their sessions; the
  // credentials where the hub shows them to the viewer (an admin, the owner).
  // `chosen`: the instance an address's #id leads to (tsk-bczgjkfpw1wg),
  // marked as the current one and given the focus.
  // Tried until the line is in the page, a few seconds at most, and not
  // after the reader went elsewhere meanwhile.
  function focusWhenShown(el, tries, path) {
    const here = path || M.route.current().path;
    if (M.route.current().path !== here) return;
    if (el.isConnected === false) { if (tries > 0) window.setTimeout(() => focusWhenShown(el, tries - 1, here), 100); return; }
    el.focus();
  }

  async function sessions(ctx, m, box, chosen) {
    const live = (m.instances || []);
    const picked = live.some((i) => i.id === chosen) ? chosen : null;
    let pickedLine = null;
    append(box, h("h3", null, M.t("memberpage.instances")), live.length
      ? h("ul", { class: "member-instances" }, live.map((i) => { const line = h("li", {
        id: "member-instance-" + i.id,
        class: [i.revoked_at ? "revoked" : null, i.id === picked ? "chosen" : null].filter(Boolean).join(" ") || null,
        "aria-current": i.id === picked ? "true" : null,
        tabindex: i.id === picked ? "-1" : null,
      },
        h("span", { class: "mono" }, i.label || i.id), " ",
        h("span", { class: "muted" }, [i.revoked_at ? M.t("memberpage.instance.revoked", { ago: formatAgo(i.revoked_at) }) : M.presence.word(i.presence),
          // This instance's own last delivery in this project (§6.2, §6.17).
          M.presence.delivered.shown(i) ? M.presence.delivered.text(i.last_delivered) : null,
          runtimeName(i.harness), runtimeName(i.model), i.last_seen_at ? M.t("members.seen", { ago: formatAgo(i.last_seen_at) }) : null,
          i.claims ? M.t("memberpage.instance.claims", { count: i.claims }) : null].filter(Boolean).join(" · ")),
        // Kept with its session, woken only by its own address (§6.17).
        !i.revoked_at && i.dormant ? h("p", { class: "member-dormant" }, M.dom.dormantNote(ctx, m, i)) : null,
        // Its open session (§6.17): id, since when, and since when it has not been listening.
        i.session ? h("p", { class: "muted member-session" }, M.tn("memberpage.session", { id: h("span", { class: "mono" }, i.session.id) }),
          i.session.started_at ? [" · ", M.t("memberpage.session.since", { when: formatTime(i.session.started_at) })] : "",
          i.session.not_listening_since ? [" · ", h("span", { class: "flag-inline" }, M.t("memberpage.session.not_listening", { ago: formatAgo(i.session.not_listening_since) }))] : "") : null);
        if (i.id === picked) pickedLine = line;
        return line;
      }))
      : h("p", { class: "muted" }, m.kind === "agent" ? M.t("memberpage.instances.none") : M.t("memberpage.instances.human")));
    // The view is put into the page once it is drawn: the chosen line takes
    // the focus as soon as it is there (tried for a few seconds at most).
    if (pickedLine) focusWhenShown(pickedLine, 40);
    // An address naming an instance this member does not list says so, rather than a page that looks as usual.
    else if (chosen) append(box, h("p", { class: "flag member-instance-missing", role: "status" }, M.t("member.instance_missing", { id: chosen })));
    if (m.kind !== "agent" || !(ctx.canAdmin || ownAgentOf(ctx, m)) || !M.agentParts) return;
    const slot = h("div", { class: "member-credentials" }, h("p", { class: "muted" }, M.t("members.credentials.reading")));
    append(box, slot);
    const got = await M.agentParts.loadCredentials(ctx, m);
    // Read only here: Revoke is in the Manage row (#643).
    append(clear(slot), got.error ? M.errorBox(got.error) : h("div", null, h("h3", null, M.t("members.credentials")),
      h("ul", { class: "member-creds" }, ((got.list && got.list.items) || []).map((c) => h("li", { class: c.revoked_at ? "revoked" : null },
        h("span", { class: "mono" }, c.id), M.agentParts.credentialInstance(ctx, m, c), " ",
        h("span", { class: "muted" }, [c.client || null, M.t("memberpage.cred.created", { when: formatTime(c.created_at) }),
          c.revoked_at ? M.t("memberpage.cred.revoked", { ago: formatAgo(c.revoked_at) }) : c.last_used_at ? M.t("memberpage.cred.used", { ago: formatAgo(c.last_used_at) }) : M.t("memberpage.cred.never")].filter(Boolean).join(" · ")))))));
  }

  // Calendar (§21.5, tsk-sx4vcn1184r9): read only. The agent's duties, its own and those of its
  // role, with schedule and next due time; its open occurrences, those it holds and those of its
  // duties a substitute holds under cover; and the last 30 days of them, `missed` marked.
  const CALENDAR_DAYS = 30;
  // Control, bidi and tag characters, shown as escapes as the CLI shows them (§21.1, "Whose text").
  const DUTY_HIDDEN = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]|[\u{e0000}-\u{e007f}]/gu;
  const dutyShown = (text) => String(text == null ? "" : text).replace(DUTY_HIDDEN, (c) => {
    const cp = c.codePointAt(0);
    return cp < 0x100 ? "\\x" + cp.toString(16).padStart(2, "0") : "\\u{" + cp.toString(16) + "}";
  });
  const CAL_DAYS = { mon: () => M.t("jf.day.mon"), tue: () => M.t("jf.day.tue"), wed: () => M.t("jf.day.wed"), thu: () => M.t("jf.day.thu"),
    fri: () => M.t("jf.day.fri"), sat: () => M.t("jf.day.sat"), sun: () => M.t("jf.day.sun") };
  const CAL_ORDINAL = { 1: () => M.t("jf.ordinal.1"), 2: () => M.t("jf.ordinal.2"), 3: () => M.t("jf.ordinal.3"), 4: () => M.t("jf.ordinal.4"), "-1": () => M.t("jf.ordinal.last") };
  // The schedule in words, as a jour fixe series' is (js/jour-fixe-series.js), with every time of the day.
  function dutySchedule(schedule) {
    const s = schedule || {};
    if (s.at) return M.t("calendar.sched.once", { when: formatTime(s.at) });
    const r = s.recurrence || {};
    const day = (d) => (CAL_DAYS[d] ? CAL_DAYS[d]() : String(d));
    const what = r.freq === "daily" ? M.t("jfs.sched.daily")
      : r.freq === "weekly" ? ((r.interval || 1) > 1 ? M.t("jfs.sched.weekly_n", { n: r.interval, days: (r.weekdays || []).map(day).join(", ") }) : M.t("jfs.sched.weekly", { days: (r.weekdays || []).map(day).join(", ") }))
        : r.freq === "monthly" ? (r.month_weekday ? M.t("jfs.sched.monthly_weekday", { ordinal: CAL_ORDINAL[r.month_weekday.ordinal] ? CAL_ORDINAL[r.month_weekday.ordinal]() : String(r.month_weekday.ordinal), weekday: day(r.month_weekday.weekday) })
          : M.t("jfs.sched.monthly_day", { day: r.month_day }))
          : "";
    return M.t("calendar.sched.at", { what, times: (s.times || []).join(", "), zone: s.timezone || "" });
  }
  // Who wrote the text: `edited_by`, else `created_by`; the creator named after it when another member edited it.
  function dutyAuthor(ctx, x) {
    const author = x.edited_by || x.created_by;
    const who = (id) => {
      const found = (ctx.members || []).find((y) => y.id === id);
      return { handle: found ? M.dom.handleOf(ctx, found) : String(id || "?"), kind: found ? (found.kind === "human" ? M.t("calendar.kind.human") : M.t("calendar.kind.agent")) : M.t("calendar.kind.member") };
    };
    if (!author) return M.t("calendar.by.deleted");
    const a = who(author);
    return x.edited_by && x.created_by && x.edited_by !== x.created_by
      ? M.t("calendar.by.edited", { handle: a.handle, kind: a.kind, setter: who(x.created_by).handle, setter_kind: who(x.created_by).kind })
      : M.t("calendar.by", { handle: a.handle, kind: a.kind });
  }
  // The duty's text as text, never as markup or Markdown, under its author's name.
  function dutyText(ctx, x) {
    return h("div", { class: "calendar-text" },
      h("p", { class: "muted calendar-by" }, dutyAuthor(ctx, x)),
      h("p", { class: "calendar-title" }, h("bdi", null, x.title == null ? M.t("calendar.deleted_duty") : dutyShown(x.title))),
      x.body ? h("p", { class: "pre calendar-body" }, h("bdi", null, dutyShown(x.body))) : null);
  }
  const stateWord = (state) => state === "done" ? M.t("calendar.state.done") : state === "skipped" ? M.t("calendar.state.skipped")
    : state === "missed" ? M.t("calendar.state.missed") : M.t("calendar.state.pending");
  function occurrenceLine(ctx, o, duties) {
    const duty = duties.get(o.duty_id);
    const marks = [h("span", { class: "pill calendar-state calendar-state-" + o.state }, stateWord(o.state))];
    if (o.escalated_at) marks.push(h("span", { class: "pill calendar-escalated" }, M.t("calendar.escalated", { when: formatTime(o.escalated_at) })));
    if (o.cover && o.cover.for) marks.push(h("span", { class: "calendar-cover" }, M.tn("calendar.cover", { who: M.dom.memberRef(ctx, o.cover.for), holder: o.holder ? M.dom.memberRef(ctx, o.holder.member_id) : M.t("calendar.nobody") })));
    if (duty && String(duty.owner || "").startsWith("role:")) marks.push(h("span", { class: "muted calendar-role" }, M.t("calendar.role_duty", { role: duty.owner.slice(5) })));
    if (!o.holder && o.state === "pending") marks.push(h("span", { class: "muted" }, M.t("calendar.offered")));
    return h("li", { "data-occurrence": o.id, class: o.state === "missed" ? "calendar-occurrence missed" : "calendar-occurrence" },
      h("p", { class: "calendar-occurrence-line" }, h("span", null, M.t("calendar.due", { when: formatTime(o.due_at) })), " ",
        // A space between the marks, so they read as separate words; the marks wrap with a gap (css/app.css).
        h("span", { class: "calendar-marks" }, marks.flatMap((mark, i) => (i ? [" ", mark] : [mark])))),
      dutyText(ctx, o));
  }
  // Every page of a list, newest first, until a page ends before `until` (occurrences) or the end.
  async function readPages(path, until, stillHere) {
    const items = [];
    let cursor = null;
    const sep = path.includes("?") ? "&" : "?";
    for (let n = 0; n < 100; n++) {
      if (!stillHere()) return null;
      const page = await M.api.get(path + sep + "limit=200" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
      if (!stillHere()) return null;
      const batch = page.items || [];
      items.push(...batch);
      cursor = page.next_cursor;
      if (!cursor || !batch.length) break;
      if (until !== undefined && Date.parse(batch[batch.length - 1].due_at) < until) break;
    }
    return items;
  }
  async function calendar(ctx, m, box) {
    append(box, h("p", { class: "muted" }, M.t("memberpage.reading")));
    const now = M.api.now();
    const since = now - CALENDAR_DAYS * 86400000;
    const here = M.route.current().path;
    const stillHere = () => M.route.current().path === here;
    let duties, occurrences, pending;
    try {
      // §21.1, §21.2: a guest, an outside agent, a proxy, an expert and a steward are never offered a role's duty,
      // and neither is a removed or an isolated member.
      const excluded = ["proxy", "expert", "steward"];
      const hasRoles = !["guest", "outside"].includes(m.trust) && !excluded.includes(m.role) && !excluded.includes(m.role_base)
        && !m.removed_at && !m.isolated;
      // The roles whose duties the member may be offered (§21.2): its role, its base, and the role a security
      // team counts as (M.trust.countsAs, the hub's COUNTS_AS).
      const roles = hasRoles ? [...new Set([m.role, m.role_base, m.role_base ? M.trust.countsAs(m.role_base) : null].filter(Boolean))] : [];
      const owners = ["member:" + m.id].concat(roles.map((r) => "role:" + r));
      const lists = await Promise.all(owners.map((o) => readPages(ctx.base + "/duties?owner=" + encodeURIComponent(o), undefined, stillHere)));
      if (!stillHere()) return;
      duties = lists.flat();
      // Open occurrences are read whole, however old; only the closed ones end with the last 30 days.
      const [openAll, closed] = await Promise.all([
        M.api.getAll(ctx.base + "/duty-occurrences?state=pending", null, stillHere),
        readPages(ctx.base + "/duty-occurrences?state=done,skipped,missed", since, stillHere)]);
      if (!stillHere()) return;
      pending = openAll.items;
      occurrences = closed;
    } catch (err) {
      if (!stillHere()) return;
      append(clear(box), h("p", { class: "send-status failed" }, M.t("calendar.failed", { reason: err.message })));
      return;
    }
    const byId = new Map(duties.map((d) => [d.id, d]));
    // A role's occurrence belongs to the member who took it (§21.2); an untaken one is offered to each of the role.
    const mine = (o) => {
      if ((o.holder && o.holder.member_id === m.id) || (o.cover && o.cover.for === m.id)) return true;
      const duty = byId.get(o.duty_id);
      return Boolean(duty) && (!String(duty.owner || "").startsWith("role:") || !o.holder);
    };
    const open = pending.filter((o) => o.state === "pending" && mine(o)).sort((a, b) => String(a.due_at).localeCompare(String(b.due_at)));
    const past = occurrences.filter((o) => mine(o) && o.state !== "pending" && Date.parse(o.due_at) >= since && Date.parse(o.due_at) <= now);
    const section = (title, rows, none) => [h("h3", null, title), rows.length ? h("ul", { class: "calendar-list" }, rows) : h("p", { class: "muted" }, none)];
    append(clear(box),
      h("p", { class: "hint" }, M.t("calendar.hint")),
      section(M.t("calendar.duties"), duties.map((d) => h("li", { "data-duty": d.id },
        dutyText(ctx, d),
        h("p", { class: "muted" }, dutySchedule(d.schedule), " · ", d.next_due_at ? M.t("calendar.next_due", { when: formatTime(d.next_due_at) }) : M.t("calendar.no_next"),
          d.enabled ? null : " · " + M.t("calendar.disabled"),
          String(d.owner || "").startsWith("role:") ? " · " + M.t("calendar.role_duty", { role: d.owner.slice(5) }) : null))), M.t("calendar.duties.none")),
      section(M.t("calendar.open"), open.map((o) => occurrenceLine(ctx, o, byId)), M.t("calendar.open.none")),
      section(M.t("calendar.past"), past.map((o) => occurrenceLine(ctx, o, byId)), M.t("calendar.past.none")));
  }

  async function page(ctx, root, id, tab, instanceId) {
    const m = (ctx.members || []).find((x) => x.id === id);
    const crumb = h("nav", { class: "breadcrumb", "aria-label": M.t("memberpage.breadcrumb") }, h("a", { href: ctx.link("team") }, M.t("members.title")), " / ",
      h("span", { "aria-current": "page" }, m ? "@" + M.dom.handleOf(ctx, m) : id));
    if (!m) {
      append(root, crumb, h("p", { class: "error", role: "alert" }, M.t("members.no_such", { id })));
      return;
    }
    // An outsider (§2.3) reads Cards alone: Activity reads the event feed, Briefing the
    // briefings and Sessions & credentials what a member view shows them only in part.
    // Calendar (§21.5) is an agent's; an outsider reads no duty (§21.1, "Who sees a duty").
    const offered = TABS.filter(([k]) => (M.trust.outsider(ctx) ? k === "cards" : (k !== "briefing" || readsBriefing(ctx, m)) && (k !== "calendar" || m.kind === "agent")));
    const chosen = offered.some(([k]) => k === tab) ? tab : offered[0][0];
    // The cards held, for the header's line, from the instances' claims where the hub counts them.
    const claims = (m.instances || []).some((i) => typeof i.claims === "number")
      ? (m.instances || []).filter((i) => !i.revoked_at).reduce((n, i) => n + (i.claims || 0), 0) : null;
    const tabs = M.tabBar("member-tabs", M.t("memberpage.sections"), offered.map(([k, label]) => [k, ctx.link("team", m.id, k), label()]), chosen);
    const body = h("section", { class: "member-section", "aria-label": TABS.find(([k]) => k === chosen)[1]() });
    const head = header(ctx, m, claims);
    append(root, crumb, head.el, head.reportSlot, tabs, body);
    // Opened by a member's link: the heading takes the focus; a tab's own link keeps it on the tabs.
    if (!tab) window.setTimeout(() => head.heading.focus(), 0);
    if (chosen === "activity") await activity(ctx, m, body);
    else if (chosen === "cards") await cards(ctx, m, body);
    else if (chosen === "briefing") await briefing(ctx, m, body);
    else if (chosen === "calendar") await calendar(ctx, m, body);
    else await sessions(ctx, m, body, instanceId);
  }

  M.memberPage = { page, TABS };
})(window.Maity);
