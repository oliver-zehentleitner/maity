// (4) Team (/<owner>/<slug>/team): everyone in the project, humans and
// agents, as a neutral list: role, owner, presence, when they joined and
// whether they are paused (docs/api.md §6.2), a link to each profile and a
// Chat button. With members:admin each row can be managed: the role, an
// agent's briefing, credentials and pause, and removal. One's own agents are
// managed on Agents (js/agents-page.js), with the parts shared from here.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo, formatTime } = M.dom;

  // Presence emits no event (docs/api.md §5.3): the view re-reads it and
  // updates the presence cells in place, so focus and forms stay.
  const PRESENCE_MS = 30000;
  // The hub's refusals in words, by field and reason; a reason the page
  // does not know is shown as it comes.
  const REFUSALS = {
    "trust:last_owner": () => M.t("members.refused.last_owner"),
    "member:last_owner": () => M.t("members.refused.last_owner"),
    "trust:humans_only": () => M.t("members.refused.humans_only"),
    "trust:unknown": () => M.t("members.refused.trust_unknown"),
    "role:unknown": () => M.t("members.refused.role_unknown"),
    "role:proxy_needs_admin": () => M.t("members.refused.proxy_needs_admin"),
    "reports_to:guest": () => M.t("members.refused.reports_to_guest"),
    "reports_to:cycle": () => M.t("members.refused.reports_to_cycle"),
    "reports_to:not_a_member": () => M.t("members.refused.reports_to_not_a_member"),
    "areas:invalid_path": () => M.t("members.refused.areas_invalid_path"),
    "areas:too_long": () => M.t("members.refused.areas_too_long"),
    "capabilities:unknown": () => M.t("members.refused.capabilities_unknown"),
    "capabilities:too_long": () => M.t("members.refused.capabilities_too_long"),
    "paused.reason:string_too_long": () => M.t("members.refused.pause_reason_too_long"),
    // §6.2 "An agent whose owner is no member".
    "member:owner_not_member": () => M.t("members.refused.owner_not_member"),
    "member:outside_owner": () => M.t("members.refused.outside_owner_lift"),
    "trust:outside_owner": () => M.t("members.refused.outside_owner_trust"),
    "role:outside_owner": () => M.t("members.refused.outside_owner_role"),
    // §2.3 "The bridge": the connection's checks, on the served side and the bridge's.
    "member:too_many": () => M.t("bridges.refused.too_many"),
    "member:security_team": () => M.t("bridges.refused.security_team"),
    "member:outside_role": () => M.t("bridges.refused.outside_role"),
    "member:role": () => M.t("bridges.refused.proxy"),
    "bridge:role": () => M.t("bridges.refused.proxy"),
    "bridge:already": () => M.t("bridges.refused.already"),
    "purpose:invalid": () => M.t("bridges.refused.purpose"),
    "purpose:plain_line": () => M.t("bridges.refused.purpose_plain_line"),
    // §6.2 "An expert's fields".
    "expert_for:expert_only": () => M.t("members.expert.refused.expert_only"),
    "expert_sources:expert_only": () => M.t("members.expert.refused.expert_only"),
    "expert_for:string_too_long": () => M.t("members.expert.refused.for_too_long"),
    "expert_sources:too_long": () => M.t("members.expert.refused.sources_too_long"),
    "expert_sources:invalid_path": () => M.t("members.expert.refused.invalid_path"),
  };
  const CYCLE = () => M.t("members.refused.reports_to_cycle");
  const BAD_AREA = () => M.t("members.refused.areas_invalid_path");
  // The hub's rules for an area (hub/src/maity_hub/routes/members.py).
  const AREA = /^[A-Za-z0-9._/-]{1,255}$/;
  const areaOk = (a) => AREA.test(a) && !a.startsWith("..") && !("/" + a + "/").includes("/../");
  const CAPABILITIES = [["tag", () => M.t("members.capability.tag")]];
  // An expert's fields (§6.2 "An expert's fields"): the hub's limits.
  const EXPERT_FOR_MAX = 120;
  const EXPERT_SOURCES_MAX = 20;

  // What an expert answers about, under its role wherever the role is shown (§2.3 "The expert").
  function expertLine(m) {
    if (!m || !M.trust.EXPERT_FIELD_ROLES.includes(m.role) || !m.expert_for) return null;
    return h("span", { class: "muted member-expert-for" }, M.t("members.expert.for", { topic: m.expert_for }));
  }
  M.expertLine = expertLine;

  // An agent whose owner holds no active membership here (§6.2). A reader who is
  // shown no owner_id gets no mark rather than a wrong one.
  function ownerOutside(ctx, m) {
    if (m.kind !== "agent" || !m.owner_id || m.removed_at) return false;
    const owner = (ctx.memberById || {})[m.owner_id];
    return !owner || !!owner.removed_at;
  }

  // The hub names each bad field (details.fields); said in words.
  // §3.1 "The owner changes the role": an owner who could not let their agent join now is refused
  // (join_rule). The refusal names the role tried and what it allows, one sentence per role a member
  // join may give (M.trust.MEMBER_ROLES) and one for a project role on such a base (the owner's
  // decision on the review of #1472, req-rsdcvzx59379); the plain sentence where neither is known.
  const JOIN_RULE = {
    coder: () => M.t("members.owner_role.join_rule.coder"),
    reviewer: () => M.t("members.owner_role.join_rule.reviewer"),
    tester: () => M.t("members.owner_role.join_rule.tester"),
    designer: () => M.t("members.owner_role.join_rule.designer"),
    writer: () => M.t("members.owner_role.join_rule.writer"),
    marketing: () => M.t("members.owner_role.join_rule.marketing"),
    manager: () => M.t("members.owner_role.join_rule.manager"),
    "red-team": () => M.t("members.owner_role.join_rule.red_team"),
    "blue-team": () => M.t("members.owner_role.join_rule.blue_team"),
    "purple-team": () => M.t("members.owner_role.join_rule.purple_team"),
    expert: () => M.t("members.owner_role.join_rule.expert"),
    steward: () => M.t("members.owner_role.join_rule.steward"),
  };
  function joinRuleWords(role, own) {
    if (Object.hasOwn(JOIN_RULE, role)) return JOIN_RULE[role]();
    const x = (own || []).find((r) => r.name === role);
    return x ? M.t("members.owner_role.join_rule.project", { role, base: M.trust.roleLabel(x.base) })
      : M.t("members.owner_role.refused_join_rule");
  }
  const joinRule = (err) => !!err && err.code === "forbidden" && !!err.details && err.details.reason === "join_rule";

  function refusal(err) {
    if (err.code === "forbidden" && err.details && err.details.reason === "humans_only") {
      return { message: M.t("members.refused.humans_only_change") };
    }
    // §2.3: granting owner, admin or proxy, and lowering or removing an owner.
    if (err.code === "forbidden" && err.details && err.details.reason === "owner_only") {
      return { message: M.t("members.refused.owner_only") };
    }
    // §6.25, §6.26: the person whose namespace holds the project, and every
    // owner of the organisation that holds it, stays an owner here.
    if (err.code === "namespace_owner") {
      return { message: M.t("members.refused.namespace_owner") };
    }
    // §2.3: only the served agent's owner connects a bridge.
    if (err.code === "forbidden" && err.details && err.details.reason === "agent_owner") {
      return { message: M.t("bridges.refused.agent_owner") };
    }
    // §3.1 "The owner changes the role": a role a member join may not give, or an
    // owner who could not create a join for the agent now.
    if (err.code === "forbidden" && err.details && err.details.reason === "member_join_limit" && err.details.field === "role") {
      return { message: M.t("members.owner_role.refused_limit") };
    }
    if (joinRule(err)) return { message: M.t("members.owner_role.refused_join_rule") };
    // §2.3 "The expert": the role expert waits until the member holds no card and none is on its way.
    if (err.code === "conflict" && err.details && err.details.reason === "holds_cards") {
      return { message: M.t("members.refused.holds_cards") };
    }
    const fields = M.dom.invalidFields(err);
    if (!fields) return err;
    const said = Object.entries(fields).map(([f, reason]) => (Object.hasOwn(REFUSALS, f + ":" + reason) ? REFUSALS[f + ":" + reason]()
      : M.t("members.refused.unknown", { field: f.replace(/_/g, " "), reason })));
    return { message: said.join(" ") };
  }

  // A change an agent's rule holds for a human's go answers 202 with the
  // consent request (docs/api.md §2.3), not with the member.
  const { isConsent } = M.trust;

  // A presence the page knows gets its dot; anything else is said as it comes.
  // Outage and cover (§6.12): a limit with its end and reason, who covers this member and
  // whom it covers. Nothing for a member who is simply available, offline or paused.
  function availabilityNodes(ctx, m) {
    const a = m.availability || {};
    const parts = [];
    if (a.state === "limited") {
      const away = a.source === "dormant" ? M.t("availability.dormant")
        : a.until ? M.t("availability.limited_until", { until: formatTime(a.until) }) : M.t("availability.limited");
      parts.push(h("span", { class: "availability-limited" }, away, a.reason ? " (" + a.reason + ")" : ""));
    }
    if (m.covered_by) parts.push(h("span", null, M.tn("availability.covered_by", { who: M.dom.memberRef(ctx, m.covered_by.member_id), ago: formatAgo(m.covered_by.since) })));
    (m.covering || []).forEach((c) => parts.push(h("span", null, M.tn("availability.covering", { who: M.dom.memberRef(ctx, c.member_id), ago: formatAgo(c.since) }))));
    return parts.length ? h("span", { class: "availability-note" }, parts) : null;
  }
  M.availabilityNodes = availabilityNodes;

  function presenceNodes(m, warn, ctx) {
    const known = M.presence.known(m.presence);
    const asleep = M.dom.dormantOf(m);
    return [known ? h("span", { class: "dot " + m.presence, "aria-hidden": "true" }) : null, known ? " " : null,
      known ? M.presence.word(m.presence) : String(m.presence || M.t("members.presence.unknown")),
      M.dom.isSilentAgent(m) ? [" · ", M.dom.silentSince(m, warn)]
        : m.last_seen_at && m.presence !== "online" ? h("span", { class: "muted" }, " · ", M.t("members.seen", { ago: formatAgo(m.last_seen_at) })) : null,
      // When it last delivered, beside the presence and never changing it (§6.2): agents only.
      M.presence.delivered.shown(m) ? h("span", { class: "muted member-delivered" }, " · ", M.presence.delivered.text(m.last_delivered)) : null,
      // Each dormant instance with the address that reaches it (§6.17); every one at rest is the team's limit (§6.12), said below.
      asleep.map((i) => h("span", { class: "member-dormant" }, " · ", M.dom.dormantNote(ctx, m, i))),
      ctx ? availabilityNodes(ctx, m) : null];
  }

  // What a member's row and an own agent's card on Agents share (js/agents-page.js):
  // the boss, the role, the expert's fields, the rulebook, the credentials, the rest,
  // the bridges, the pause and the removal, each written through act. The picture and
  // the profile's deletion are the profile card's part (js/account.js profileParts):
  // here `picturePart` feeds it the profile read from GET /agents/{id}, while Agents passes
  // the profile it holds. view: {status, keyed, edits, open, reload, redraw}.
  function memberParts(ctx, view) {
    const { status, keyed, edits, open } = view;
    const reload = () => view.reload();
    const redraw = (focusKey) => view.redraw(focusKey);

    // Who paused it is a member like any other: a link to them.
    function pausedText(m) {
      const p = m.paused;
      if (!p) return "";
      const o = { ago: formatAgo(p.since), reason: p.reason || "" };
      if (p.by === m.id) return p.reason ? M.t("members.paused.self_reason", o) : M.t("members.paused.self", o);
      const by = M.dom.memberRef(ctx, p.by);
      return p.reason ? M.tn("members.paused.by_reason", Object.assign(o, { by })) : M.tn("members.paused.by", Object.assign(o, { by }));
    }

    // A write and the re-read after it are told apart: a write that went
    // through is said as done even when the list cannot be read afterwards.
    // `settled` runs once the hub has taken the call (a change or a consent
    // request), before the list is read again and drawn. The outcome is said
    // once the list is drawn again, so "Saved" means the rows show it and
    // nothing is replaced under the next click.
    // `consent`, where given, is read after the reload: `applied`, the fields that took effect
    // although the rest waits for a consent, and `owner`, the agent's owner. For another owner's
    // agent (§6.2) the hub applies a `reports_to` to a boss of the same owner, or none, at once,
    // and lets one to another owner's member wait too, so only the reloaded state tells which.
    async function act(label, done, call, focusKey, settled, consent) {
      status.busy(M.t("members.act.busy", { action: label }));
      let answer;
      try {
        answer = await call();
      } catch (err) {
        status.fail((reason) => M.t("members.act.failed", { action: label, reason }), refusal(err));
        return false;
      }
      if (settled) settled();
      try {
        await reload();
        redraw(focusKey);
      } catch (err) {
        status.fail((reason) => M.t("members.act.refresh_failed", { done, reason }), err);
        return isConsent(answer) ? "consent" : true;
      }
      status.done();
      // Waiting for a human's go is no change yet: said as such.
      append(status.el, isConsent(answer)
        ? h("span", { class: "flag" }, consentWords(answer, consent ? consent() : {}))
        : h("span", { class: "ok" }, done));
      return isConsent(answer) ? "consent" : true;
    }

    // Waiting for a human's go: whose, and the request it waits on, in one sentence.
    // Another owner's agent waits for a human (§6.2) the hub names `human:<id>`: by name where
    // they are a member here, otherwise as the agent's owner, or as a boss's owner where the
    // request the hub answered with is another human's (a cross-owner `reports_to` on its own:
    // with a held field the field consent, the owner's, is the answer); never as the raw address.
    function consentWords(answer, { applied = [], owner = null } = {}) {
      const to = answer.to || "";
      const human = to.startsWith("human:") ? to.slice("human:".length) : null;
      const known = human && (ctx.members || []).some((x) => x.id === human);
      const outside = human && !known ? (owner && human !== owner ? M.t("members.consent.boss_owner") : M.t("members.consent.owner")) : null;
      const who = to === "owner" ? M.t("members.consent.owner") : outside || ctx.nameOf(human || to);
      const o = { who, id: answer.id, title: answer.title || "" };
      if (applied.length) {
        o.fields = M.fmt.list(applied);
        return answer.title ? M.t("members.consent.partly_titled", o) : M.t("members.consent.partly", o);
      }
      return answer.title ? M.t("members.consent.waiting_titled", o) : M.t("members.consent.waiting", o);
    }

    // One's own agent, as a human: its rulebook, credentials and picture are theirs (§6.18, §6.10).
    // An outsider (docs/api.md §2.3) sets nothing here, not even for an agent of their own: the
    // project's own views of it are read-only for them. Not `live` on purpose: the admin's row of a
    // removed agent of one's own keeps its picture and rulebook, and the parts that must not act on
    // it check removed_at themselves. The list's own gates ask `ownLive` (tsk-7q3epb5b70ww).
    const ownAgent = (m) => M.trust.managesOwn(ctx, m);

    // An agent's credentials, read when its row first opens and kept across
    // redraws; a failed read costs that row its list, not the view.
    const credsOf = new Map();
    function credentialsPart(m) {
      const P = M.agentParts;
      if (!P) return null;
      // A list: it keeps the panel's full width beside the form column (web/context/shell.md).
      const slot = h("div", { class: "member-credentials full-width" });
      // A revocation reads this row's list again, in place: the row stays
      // open and the focus goes to the list's heading.
      const revoked = () => {
        credsOf.delete(m.id);
        load(true);
        // Whoever shows a count of this member's instances (Your agents) reads it again.
        if (view.revoked) view.revoked(m);
      };
      const fill = (got, refocus) => {
        append(clear(slot), got.error
          ? h("div", { class: "credentials" }, h("h4", { class: "credentials-title" }, M.t("members.credentials")), M.errorBox(got.error))
          : P.credentials(ctx, m, got.list, revoked));
        const head = refocus && slot.querySelector(".credentials-title");
        if (head) { head.setAttribute("tabindex", "-1"); head.focus(); }
      };
      function load(refocus) {
        const known = credsOf.get(m.id);
        if (known && !known.then) { fill(known, refocus); return; }
        if (!refocus) append(slot, h("p", { class: "muted" }, M.t("members.credentials.reading")));
        const reading = known || P.loadCredentials(ctx, m).then((got) => { credsOf.set(m.id, got); return got; });
        credsOf.set(m.id, reading);
        reading.then((got) => { if (slot.isConnected !== false) fill(got, refocus); });
      }
      load(false);
      return slot;
    }

    // One's own agent's picture (§6.10: the profile's owner sets it). The
    // member list has no avatar_source, the agent's profile has: read by
    // itself (GET /agents/{id}, §6.3, the owner's, a deleted one included)
    // when its row first opens, kept across redraws. A profile gone is the
    // read's error, a deleted one is said as such (tsk-7q3epb5b70ww).
    const profileOf = new Map();
    const ownProfile = (id) => M.api.get("/agents/" + encodeURIComponent(id));
    function picturePart(m) {
      if (!ownAgent(m) || !M.profileParts) return null;
      const slot = h("div", { class: "member-picture" });
      const changed = (answer, words) => {
        profileOf.set(m.id, Object.assign({}, profileOf.get(m.id), answer));
        act(M.t("members.picture.changing"), words, () => Promise.resolve(answer), null);
      };
      const fill = (profile) => append(clear(slot), h("h4", { class: "member-picture-title" }, M.t("members.picture")),
        // The picture and the deletion (§6.10, §6.3), the profile card's part (js/account.js profileParts).
        profile.error ? M.errorBox(profile.error)
          : profile.deleted_at ? h("p", { class: "muted member-picture-deleted" }, M.t("members.picture.deleted", { handle: profile.handle }))
          : M.profileParts(Object.assign({}, m, profile), changed, (answer, words) => {
            open.delete(m.id);
            profileOf.delete(m.id);
            act(M.t("members.deleting"), words, () => Promise.resolve(answer), null);
          }));
      const known = profileOf.get(m.id);
      if (known && !known.then) { fill(known); return slot; }
      append(slot, h("p", { class: "muted" }, M.t("members.picture.reading")));
      const reading = known || ownProfile(m.id)
        .then((a) => ({ avatar_url: a.avatar_url, avatar_source: a.avatar_source, avatar_motif: a.avatar_motif || null, handle: a.handle || m.handle, memberships: a.memberships || [],
          deleted_at: a.deleted_at || null }), (error) => ({ error }))
        .then((got) => { profileOf.set(m.id, got); return got; });
      profileOf.set(m.id, reading);
      reading.then((got) => { if (slot.isConnected !== false) fill(got); });
      return slot;
    }

    // The team's rulebook (docs/api.md §6.18, tsk-xzbk67raztm0): for the
    // human who owns the agent profile only, as the hub allows it; other
    // viewers see none of it. Only the fields that changed are sent.
    const DISTRIBUTION = [["free", () => M.t("team.distribution.free")], ["lead", () => M.t("team.distribution.lead")], ["round_robin", () => M.t("team.distribution.round_robin")]];
    const WAKE = [["all", () => M.t("team.wake.all")], ["lead", () => M.t("team.wake.lead")], ["next_free", () => M.t("team.wake.next_free")]];
    function teamForm(m, memberPath) {
      if (!ownAgent(m)) return null;
      const t = Object.assign({ max_instances: 1, distribution: "free", lead_instance: null, wake: "all", review_within_team: false }, m.team || {});
      const id = (what) => "team-" + what + "-" + m.id;
      const active = (m.instances || []).filter((i) => !i.revoked_at);
      const max = keyed("team-max:" + m.id, h("input", { id: id("max"), type: "number", min: "1", max: "16", step: "1", "aria-describedby": id("max") + "-hint" }));
      max.value = String(t.max_instances);
      const pick = (what, list, value) => {
        const s = h("select", { id: id(what) }, list.map(([v, l]) => h("option", { value: v }, typeof l === "function" ? l() : l)));
        s.value = value;
        return s;
      };
      const distribution = pick("distribution", DISTRIBUTION, t.distribution);
      const wake = pick("wake", WAKE, t.wake);
      // A dormant instance is not offered: the hub refuses it as a lead (§6.17). A lead revoked since
      // stays chosen, marked, so saving another field does not clear it.
      const gone = t.lead_instance && !active.some((i) => i.id === t.lead_instance) ? [[t.lead_instance, M.t("team.lead.revoked", { id: t.lead_instance })]] : [];
      const lead = pick("lead", [["", M.t("team.lead.none")]].concat(active.filter((i) => !i.dormant || i.id === t.lead_instance).map((i) => [i.id, i.label ? M.t("team.lead.labelled", { label: i.label, id: i.id }) : "#" + i.id]), gone), t.lead_instance || "");
      const review = h("input", { id: id("review"), type: "checkbox" });
      review.checked = !!t.review_within_team;
      const error = h("p", { class: "field-error", id: id("error"), role: "alert" });
      const save = h("button", { type: "submit" }, M.t("team.save"));
      return h("form", {
        class: "member-team",
        "aria-labelledby": id("title"),
        onsubmit: async (e) => {
          e.preventDefault();
          error.textContent = "";
          const n = Number(max.value);
          if (!Number.isInteger(n) || n < 1 || n > 16) { error.textContent = M.t("team.max.invalid"); max.focus(); return; }
          if ((distribution.value === "lead" || wake.value === "lead") && !lead.value) {
            error.textContent = M.t("team.lead.needed"); lead.focus(); return;
          }
          const want = { max_instances: n, distribution: distribution.value, lead_instance: lead.value || null, wake: wake.value, review_within_team: review.checked };
          const team = {};
          Object.keys(want).forEach((k) => { if (want[k] !== t[k]) team[k] = want[k]; });
          if (!Object.keys(team).length) { status.ok(M.t("members.unchanged")); return; }
          save.disabled = true;
          await act(M.t("team.saving"), M.t("team.saved", { name: m.display_name }), () => M.api.patch(memberPath, { team }), "team-max:" + m.id);
          save.disabled = false;
        },
      },
      h("h4", { id: id("title") }, M.t("team.title")),
      h("p", { class: "hint" }, M.t("team.hint")),
      h("label", { for: id("max") }, M.t("team.max")), max,
      h("p", { class: "hint", id: id("max") + "-hint" }, M.t("team.max.hint", { count: active.length })),
      h("label", { for: id("distribution") }, M.t("team.distribution")), distribution,
      h("label", { for: id("lead") }, M.t("team.lead")), lead,
      h("label", { for: id("wake") }, M.t("team.wake")), wake,
      h("label", { class: "check", for: id("review") }, review, " ", M.t("team.review")),
      error,
      t.updated_by ? h("p", { class: "muted" }, M.t("team.last_set", { handle: t.updated_by.handle || t.updated_by.id }), t.updated_at ? " · " + formatTime(t.updated_at) : "") : null,
      h("div", { class: "actions" }, save));
    }

    // The pause (§6.2), with members:admin or line:lead: a form with a reason, or Clear pause.
    function pausePart(m, memberPath) {
      const reasonId = "member-pause-" + m.id;
      const reason = keyed("reason:" + m.id, h("input", { id: reasonId, placeholder: M.t("members.pause.placeholder"), autocomplete: "off" }));
      reason.value = (edits.get(m.id) || {}).reason || "";
      reason.addEventListener("input", () => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { reason: reason.value })); });
      const words = M.pauseWords || { effect: "", paused: "" };
      return m.paused
        ? h("div", { class: "member-pause" }, h("span", null, pausedText(m)),
          m.paused.by === m.id ? null : h("p", { class: "hint" }, words.paused),
          keyed("unpause:" + m.id, h("button", {
            type: "button",
            onclick: () => act(M.t("members.pause.clearing"), M.t("members.pause.cleared", { name: m.display_name }),
              () => M.api.patch(memberPath, { paused: null }), "reason:" + m.id),
          }, M.t("members.pause.clear"))))
        : h("form", {
          class: "inline-form member-pause",
          onsubmit: (e) => {
            e.preventDefault();
            if (!reason.value.trim()) { reason.focus(); return; }
            act(M.t("members.pause.pausing"), M.t("members.pause.done", { name: m.display_name }), () => M.api.patch(memberPath, { paused: { reason: reason.value.trim() } }), "unpause:" + m.id,
              () => { const d = edits.get(m.id); if (d) delete d.reason; });
          },
        }, h("label", { for: reasonId }, M.t("members.pause.label")), reason,
        h("button", { type: "submit" }, M.t("members.pause.submit")),
        h("p", { class: "hint" }, words.effect));
    }

    // Put an instance to rest or wake it (§6.17): its owner, or a human with
    // members:admin, whose change to another owner's agent waits for that
    // owner's consent. The lead instance is not offered: the hub refuses it.
    function dormantPart(m, memberPath) {
      if (m.kind !== "agent" || ctx.me.kind !== "human" || !(ownAgent(m) || ctx.canAdmin)) return null;
      const active = (m.instances || []).filter((i) => !i.revoked_at);
      if (!active.length) return null;
      const lead = (m.team || {}).lead_instance;
      const address = (i) => "@" + (M.dom.handleOf(ctx, m) || m.handle) + "#" + i.id;
      return h("div", { class: "member-dormant-part" },
        h("h4", null, M.t("instance.rest.title")),
        h("p", { class: "hint" }, M.t("instance.rest.hint")),
        h("ul", { class: "member-dormant-list" }, active.map((i) => h("li", null,
          h("span", { class: "mono" }, address(i)), " ",
          i.dormant ? h("span", { class: "muted" }, M.dom.dormantNote(ctx, m, i)) : null, " ",
          i.dormant
            ? keyed("dormant:" + m.id + ":" + i.id, h("button", { type: "button", onclick: () => act(M.t("instance.wake.busy"), M.t("instance.wake.done", { address: address(i) }),
              () => M.api.patch(memberPath, { dormant: false, instance: i.id }), "dormant:" + m.id + ":" + i.id) }, M.t("instance.wake", { address: address(i) })))
            : i.id === lead ? h("span", { class: "muted" }, M.t("instance.rest.lead"))
              : keyed("dormant:" + m.id + ":" + i.id, h("button", { type: "button", onclick: () => act(M.t("instance.rest.busy"), M.t("instance.rest.done", { address: address(i) }),
                () => M.api.patch(memberPath, { dormant: true, instance: i.id }), "dormant:" + m.id + ":" + i.id) }, M.t("instance.rest", { address: address(i) })))))));
    }

    // An expert's fields (§6.2 "An expert's fields"): what it answers about and the paths it
    // learned, set by its owner or an admin, alone in their own PATCH, at once and with no
    // consent; only while the role is expert or steward (§2.3 "The steward"). A human expert
    // or steward (an invitation gives the role, §3.4) has the fields too, and only an admin
    // sets them, as nobody owns a human's profile. A steward with neither field yet, one that
    // became steward by a role change, starts from the steward's defaults, saved only with
    // the form.
    function expertPart(m, memberPath) {
      if (!M.trust.EXPERT_FIELD_ROLES.includes(m.role) || m.removed_at || ctx.me.kind !== "human" || !((m.kind === "agent" && ownAgent(m)) || ctx.canAdmin)) return null;
      const id = (what) => "member-expert-" + what + "-" + m.id;
      const draft = edits.get(m.id) || {};
      const keep = (k, v) => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { [k]: v })); };
      const steward = m.role === "steward";
      const prefilled = steward && !m.expert_for && !(m.expert_sources || []).length;
      const topic = keyed("expert-for:" + m.id, h("input", { id: id("for"), maxlength: String(EXPERT_FOR_MAX), autocomplete: "off", placeholder: M.t("members.expert.for.placeholder") }));
      topic.value = draft.expertFor !== undefined ? draft.expertFor : m.expert_for || (prefilled ? M.trust.STEWARD_EXPERT_FOR : "");
      const sources = keyed("expert-sources:" + m.id, h("input", { id: id("sources"), autocomplete: "off", spellcheck: "false", placeholder: M.t("members.expert.sources.placeholder") }));
      sources.value = draft.expertSources !== undefined ? draft.expertSources
        : (prefilled ? M.trust.STEWARD_SOURCES : m.expert_sources || []).join(", ");
      topic.addEventListener("input", () => keep("expertFor", topic.value));
      sources.addEventListener("input", () => keep("expertSources", sources.value));
      const error = h("p", { class: "field-error", id: id("sources") + "-error", role: "alert" });
      sources.setAttribute("aria-describedby", id("sources") + "-hint " + id("sources") + "-error");
      topic.setAttribute("aria-describedby", id("for") + "-hint");
      const fail = (text) => { error.textContent = text; sources.setAttribute("aria-invalid", "true"); status.fail(M.t("members.edit.not_saved"), { message: text }); sources.focus(); };
      return h("form", {
        class: "member-expert field-stack",
        onsubmit: (e) => {
          e.preventDefault();
          error.textContent = "";
          sources.removeAttribute("aria-invalid");
          const body = {};
          // The hub folds whitespace into one line; compared the same way.
          const text = topic.value.split(/\s+/).filter(Boolean).join(" ");
          if (text !== (m.expert_for || "")) body.expert_for = text || null;
          const list = [...new Set(sources.value.split(",").map((a) => a.trim()).filter(Boolean))];
          if (list.some((a) => !areaOk(a))) { fail(M.t("members.expert.refused.invalid_path")); return; }
          if (list.length > EXPERT_SOURCES_MAX) { fail(M.t("members.expert.refused.sources_too_long")); return; }
          if (list.join("\n") !== (m.expert_sources || []).join("\n")) body.expert_sources = list;
          if (!Object.keys(body).length) { status.ok(M.t("members.unchanged")); return; }
          act(M.t("members.expert.saving"), M.t("members.expert.saved", { name: m.display_name }),
            () => M.api.patch(memberPath, body), "expert-for:" + m.id,
            () => { const d = edits.get(m.id); if (d) { delete d.expertFor; delete d.expertSources; } });
        },
      }, h("h4", null, steward ? M.t("members.steward.title") : M.t("members.expert.title")),
      prefilled ? h("p", { class: "hint member-steward-prefilled" }, M.t("members.steward.prefilled")) : null,
      h("label", { for: id("for") }, M.t("members.expert.for.label")), topic,
      h("p", { class: "hint", id: id("for") + "-hint" }, M.t("members.expert.for.hint")),
      h("label", { for: id("sources") }, M.t("members.expert.sources.label")), sources,
      h("p", { class: "hint", id: id("sources") + "-hint" }, M.t("members.expert.sources.hint")),
      error,
      h("div", { class: "actions" }, h("button", { type: "submit" }, M.t("members.expert.save"))));
    }

    // Lifting (§6.2): the events of the isolation stay readable unless the
    // box is ticked; then they stay hidden from the agent for good. Unticked
    // by default (the maintainer, tsk-zwxtdfmdscf7).
    function liftForm(m, isoPath) {
      const hideId = "member-lift-hide-" + m.id;
      const hide = keyed("lift-hide:" + m.id, h("input", { type: "checkbox", id: hideId }));
      // The choice survives a redraw (another action, the presence refresh) as the isolation's reason does.
      hide.checked = !!(edits.get(m.id) || {}).liftHide;
      hide.addEventListener("change", () => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { liftHide: hide.checked })); });
      return h("form", {
        class: "inline-form member-lift",
        onsubmit: (e) => {
          e.preventDefault();
          // The end of an isolation can bring the agent into the restricted-access set (§6.1).
          const ahead = M.restricted ? M.restricted.ahead(ctx, (members) => members.map((x) => (x.id === m.id ? Object.assign(x, { isolated: null }) : x))) : null;
          if (ahead && !window.confirm(ahead + "\n\n" + M.t("members.ahead.confirm"))) return;
          const done = hide.checked ? M.t("members.isolate.lifted_hidden", { name: m.display_name }) : M.t("members.isolate.lifted", { name: m.display_name });
          act(M.t("members.isolate.lifting"), done,
            () => (hide.checked ? M.api.del(isoPath, { hide_isolation_events: true }) : M.api.del(isoPath)), "isolate-reason:" + m.id,
            () => { const d = edits.get(m.id); if (d) delete d.liftHide; });
        },
      },
      h("label", { class: "check", for: hideId }, hide, " ", M.t("members.isolate.hide")),
      h("p", { class: "hint" }, M.t("members.isolate.hide.hint")),
      keyed("lift:" + m.id, h("button", { type: "submit" }, M.t("members.isolate.lift"))));
    }

    // Isolation (§6.2): a human with members:admin stops any agent member at
    // once, whoever owns it, with a reason; lifted again by Lift isolation.
    function isolatePart(m, memberPath) {
      if (m.kind !== "agent" || ctx.me.kind !== "human" || !ctx.canAdmin) return null;
      const isoPath = memberPath + "/isolate";
      if (m.isolated) {
        return h("div", { class: "member-isolate" },
          h("p", null, h("span", { class: "badge member-isolated" }, M.t("members.isolated.badge")), " ",
            // The hub's own isolation has no member to name (§6.2, isolated.by: "hub").
            m.isolated.by === "hub"
              ? M.t("members.isolated.by_hub", { ago: formatAgo(m.isolated.since) })
              : M.tn("members.isolated.since", { by: M.dom.memberRef(ctx, m.isolated.by), ago: formatAgo(m.isolated.since), reason: m.isolated.reason })),
          liftForm(m, isoPath));
      }
      const reasonId = "member-isolate-" + m.id;
      const reason = keyed("isolate-reason:" + m.id, h("input", { id: reasonId, maxlength: "500", autocomplete: "off" }));
      reason.value = (edits.get(m.id) || {}).isolate || "";
      reason.addEventListener("input", () => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { isolate: reason.value })); });
      return h("form", {
        class: "inline-form member-isolate",
        onsubmit: (e) => {
          e.preventDefault();
          const why = reason.value.trim();
          if (!why) { reason.focus(); return; }
          if (!window.confirm(M.t("members.isolate.confirm", { name: m.display_name }))) return;
          act(M.t("members.isolate.isolating"), M.t("members.isolate.done", { name: m.display_name }),
            () => M.api.post(isoPath, { reason: why }), "lift:" + m.id,
            () => { const d = edits.get(m.id); if (d) delete d.isolate; });
        },
      }, h("label", { for: reasonId }, M.t("members.isolate.label")), reason,
      h("button", { type: "submit", class: "danger" }, M.t("members.isolate.submit")),
      h("p", { class: "hint" }, M.t("members.isolate.hint")));
    }

    // after(removed): what follows a removal that went through.
    function removePart(m, memberPath, self, after) {
      // A member with trust owner is removed only by an owner (owner_only, §2.3).
      if (M.trust.owner(m) && !ctx.isOwner) return null;
      return h("div", { class: "member-remove" }, h("button", {
        type: "button",
        class: "danger",
        onclick: async () => {
          const o = { name: m.display_name, project: ctx.project.name || ctx.slug };
          const ask = m.kind === "agent" ? M.t("members.remove.confirm_agent", o) : self ? M.t("members.remove.confirm_self", o) : M.t("members.remove.confirm_human", o);
          if (!window.confirm(ask)) return;
          open.delete(m.id);
          const removed = await act(M.t("members.removing"), M.t("members.removed", { name: m.display_name }), () => M.api.del(memberPath));
          if (removed && after) after(removed);
        },
      }, M.t("members.remove")));
    }

    // Whom one's own agent reports to, for its human owner whatever their
    // trust and role (§2.3): nobody, the owner (where a member here), or
    // another of the owner's agents in the project, which apply at once;
    // or a member of another owner, a cross-owner edge that waits for the
    // other side's consent (§6.2, "Own consent"), marked in its option. Only
    // reports_to is sent. A boss the list leaves out stays chosen, marked,
    // so that saving does not end it unasked.
    function reportsToPart(m, memberPath) {
      if (!ownAgent(m) || m.removed_at) return null;
      const id = "owner-reports-" + m.id;
      const members = ctx.members || [];
      // Never a guest (§2.3), never one that would close a circle.
      const offered = members.filter((x) => !x.removed_at && x.id !== m.id && !M.trust.guest(x) && !M.trust.closesCircle(members, m, x.id));
      // One's own first, then the bosses of other owners.
      const mine = offered.filter((x) => M.trust.ownBoss(ctx, x));
      const others = offered.filter((x) => !mine.includes(x));
      const options = [["", M.t("members.reports.nobody")]].concat(mine.concat(others).map((x) => [x.id, M.trust.bossLabel(ctx, x)]));
      if (m.reports_to && !options.some(([v]) => v === m.reports_to)) {
        options.push([m.reports_to, M.t("members.reports.other_owner", { name: ctx.nameOf(m.reports_to) })]);
      }
      const pick = keyed("owner-reports:" + m.id, h("select", { id }, options.map(([v, l]) => h("option", { value: v }, l))));
      pick.value = m.reports_to || "";
      const save = h("button", { type: "submit", class: "small" }, M.t("members.reports.save"));
      return h("form", {
        class: "inline-form owner-reports",
        onsubmit: async (e) => {
          e.preventDefault();
          const to = pick.value || null;
          if (to === (m.reports_to || null)) { status.ok(M.t("members.reports.unchanged")); return; }
          save.disabled = true;
          await act(M.t("members.reports.saving"), to ? M.t("members.reports.saved", { name: m.display_name, boss: ctx.nameOf(to) })
            : M.t("members.reports.saved_nobody", { name: m.display_name }),
            () => M.api.patch(memberPath, { reports_to: to }), "owner-reports:" + m.id, null, () => ({ owner: m.owner_id }));
          save.disabled = false;
        },
      }, h("label", { for: id }, M.t("members.reports.label")), pick, save,
      h("p", { class: "hint" }, M.t("members.reports.hint")));
    }

    // The role of one's own agent, as its owner without members:admin sets it
    // (§3.1 "The owner changes the role"): while they could create a join for it
    // now (trust member, member_agents on, the membership within the member
    // limits), to a role a member join could give, a project role on such a base
    // included. Otherwise, and for its areas always, the line says who sets them.
    function rolePart(m, memberPath) {
      if (!ownAgent(m) || m.removed_at || ctx.canAdmin) return null;
      const id = "owner-role-" + m.id;
      const policy = (ctx.project && ctx.project.policy) || {};
      const within = M.trust.MEMBER_TRUSTS.includes(m.trust) && M.trust.MEMBER_ROLES.includes(m.role_base || m.role);
      const may = ctx.trust === "member" && policy.member_agents !== "off" && within;
      const areas = h("p", { class: "muted owner-role-areas" }, (m.areas || []).length
        ? M.t("members.owner_role.areas", { areas: M.fmt.list(m.areas) }) : M.t("members.owner_role.no_areas"));
      if (!may) {
        return h("div", { class: "owner-role" },
          h("p", { class: "muted owner-role-fixed" }, M.t("members.owner_role.fixed", { role: M.trust.keptCustom(m) ? M.trust.customWord(m.role) : M.trust.roleLabel(m.role) })), areas);
      }
      const pick = keyed("owner-role:" + m.id, h("select", { id }));
      // The project's own roles on a base a member join may give (§2.3), read once per view.
      const memberBase = (list) => list.filter((x) => M.trust.MEMBER_ROLES.includes(x.base));
      let own = memberBase(M.trust.projectRoles(ctx));
      const fill = () => {
        const offered = M.trust.offeredRoles(ctx, null, { member: true }).concat(own.map((x) => x.name));
        if (!offered.includes(m.role)) offered.push(m.role);
        M.trust.fillRoles(pick, offered, pick.value || M.trust.currentValue(m), M.trust.currentValue(m), own, m);
      };
      const help = M.trust.roleHint(pick);
      fill();
      // Where the read of the project's roles fails, the picker keeps the built-in roles and the
      // line under it says so, with Try again (review of #1472): the owner would otherwise not know
      // that the project's own roles are missing from it.
      const roles = M.readNote(pick, id + "-read", (reason) => M.t("roles.load_failed", { reason }), async () => {
        await M.trust.rolesRead(ctx);
        own = memberBase(M.trust.projectRoles(ctx));
        fill();
      });
      roles.start();
      const save = h("button", { type: "submit", class: "small" }, M.t("members.owner_role.save"));
      return h("form", {
        class: "inline-form owner-role",
        onsubmit: async (e) => {
          e.preventDefault();
          if (pick.value === M.trust.currentValue(m)) { status.ok(M.t("members.owner_role.unchanged")); return; }
          const tried = pick.value;
          save.disabled = true;
          await act(M.t("members.owner_role.saving"), M.t("members.owner_role.saved", { name: m.display_name, role: M.trust.roleLabel(tried) }),
            () => M.api.patch(memberPath, { role: tried }).catch((err) => { throw joinRule(err) ? { message: joinRuleWords(tried, own) } : err; }),
            "owner-role:" + m.id);
          save.disabled = false;
        },
      }, h("label", { for: id }, M.t("members.owner_role.label")), pick, save, help, roles.el,
      h("p", { class: "hint" }, M.t("members.owner_role.hint")), areas);
    }

    // Bridges (§2.3 "The bridge"): the connections that serve this agent and those it
    // serves, each with its purpose; End for either agent's owner or members:admin.
    // Its owner connects a new one: an agent of the project and what for (1–200
    // characters). Across owners the hub files the bridge owner's and the project's
    // consent and answers 202 with the first; nothing is connected until both said go.
    function bridgesPart(m, memberPath) {
      if (m.kind !== "agent" || !Array.isArray(m.bridges)) return null;
      const mine = ownAgent(m);
      const byId = ctx.memberById || {};
      // Not M.trust.ownAgent (tsk-kgph82yystd8): this asks only for the owner of whatever member
      // a bridge names, with no kind check, and a removed one still counts; kept as it is.
      const owns = (id) => !!byId[id] && byId[id].owner_id === ctx.me.id;
      const serving = m.bridging_for || [];
      if (!mine && !ctx.canAdmin && !m.bridges.some((c) => owns(c.member_id)) && !serving.some((c) => owns(c.member_id))) return null;
      // servedId: whose membership holds the connection (its bridges list).
      const line = (c, words, servedId) => h("li", { class: "bridge", "data-bridge": c.id }, words,
        c.cross_owner ? [" ", h("span", { class: "badge bridge-cross" }, M.t("bridges.cross_owner"))] : null,
        mine || ctx.canAdmin || owns(c.member_id) ? [" ", keyed("bridge-end:" + c.id, h("button", {
          type: "button", class: "small bridge-end", "aria-label": M.t("bridges.end_label", { purpose: c.purpose }),
          onclick: () => act(M.t("bridges.ending"), M.t("bridges.ended", { purpose: c.purpose }),
            () => M.api.del(ctx.base + "/members/" + encodeURIComponent(servedId) + "/bridges/" + encodeURIComponent(c.id)), "bridge-pick:" + m.id),
        }, M.t("bridges.end")))] : null);
      const lists = [
        m.bridges.length ? h("ul", { class: "bridges-list bridges-serving-this" }, m.bridges.map((c) =>
          line(c, M.tn("bridges.serves_this", { member: M.dom.memberRef(ctx, c.member_id), purpose: c.purpose }), m.id))) : null,
        serving.length ? h("ul", { class: "bridges-list bridges-serving-other" }, serving.map((c) =>
          line(c, M.tn("bridges.serves_other", { member: M.dom.memberRef(ctx, c.member_id), purpose: c.purpose }), c.member_id))) : null,
        !m.bridges.length && !serving.length ? h("p", { class: "muted" }, M.t("bridges.none")) : null,
      ];
      return h("div", { class: "member-bridges" }, h("h5", null, M.t("bridges.title")), lists, mine ? connectForm(m, memberPath) : null);
    }

    function connectForm(m, memberPath) {
      const choices = (ctx.members || []).filter((x) => x.kind === "agent" && x.id !== m.id && !x.removed_at && x.role !== "proxy"
        && !m.bridges.some((c) => c.member_id === x.id));
      if (!choices.length) return h("p", { class: "hint" }, M.t("bridges.no_choice"));
      const pickId = "bridge-pick-" + m.id, purposeId = "bridge-purpose-" + m.id;
      const pick = keyed("bridge-pick:" + m.id, h("select", { id: pickId }, choices.map((x) => h("option", { value: x.id }, x.display_name + " (@" + x.handle + ")"))));
      const purpose = keyed("bridge-purpose:" + m.id, h("input", { id: purposeId, maxlength: "200", autocomplete: "off", placeholder: M.t("bridges.purpose_placeholder") }));
      const draft = edits.get(m.id) || {};
      if (draft.bridgePick && choices.some((x) => x.id === draft.bridgePick)) pick.value = draft.bridgePick;
      purpose.value = draft.bridgePurpose || "";
      pick.addEventListener("change", () => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { bridgePick: pick.value })); });
      purpose.addEventListener("input", () => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { bridgePurpose: purpose.value })); });
      return h("form", {
        class: "member-bridge-connect field-stack",
        onsubmit: (e) => {
          e.preventDefault();
          if (!purpose.value.trim()) { purpose.focus(); return; }
          connect(m, memberPath, pick.value, purpose.value.trim());
        },
      }, h("label", { for: pickId }, M.t("bridges.pick")), pick,
      h("label", { for: purposeId }, M.t("bridges.purpose")), purpose,
      h("p", { class: "hint" }, M.t("bridges.hint")),
      h("button", { type: "submit" }, M.t("bridges.connect")));
    }

    // Said here rather than through act(): across owners two humans decide, the
    // bridge's owner and the project, and the 202 names only the first.
    async function connect(m, memberPath, bridgeId, purpose) {
      const label = M.t("bridges.connecting");
      const bridge = (ctx.memberById || {})[bridgeId];
      status.busy(M.t("members.act.busy", { action: label }));
      let answer;
      try {
        answer = await M.api.post(memberPath + "/bridges", { bridge: bridgeId, purpose });
      } catch (err) {
        status.fail((reason) => M.t("members.act.failed", { action: label, reason }), refusal(err));
        return;
      }
      const draft = edits.get(m.id);
      if (draft) { delete draft.bridgePurpose; delete draft.bridgePick; }
      const done = bridge ? M.t("bridges.connected", { name: bridge.display_name }) : M.t("bridges.connected_plain");
      try {
        await reload();
        redraw("bridge-pick:" + m.id);
      } catch (err) {
        status.fail((reason) => M.t("members.act.refresh_failed", { done, reason }), err);
        return;
      }
      status.done();
      append(status.el, isConsent(answer)
        ? h("span", { class: "flag" }, M.tn("bridges.waiting", { owner: bridge && bridge.owner_id ? M.dom.memberRef(ctx, bridge.owner_id) : M.t("members.consent.owner") }))
        : h("span", { class: "ok" }, done));
    }

    // The owner's preferences switch (§19.4), where the hub sends the field: one condition for the Members
    // row and the Agents card (tsk-kgph82yystd8). The admin's Members row asks it for one's own agent only.
    function preferencesPart(m) {
      return M.preferences && "owner_preferences" in m ? M.preferences.ownerToggle(ctx, m) : null;
    }

    // What its owner sets on one's own agent, in this order wherever it stands together: whom it reports to,
    // its role, an expert's fields (§2.3, §3.1, §6.2), each part with its own conditions. The Members row
    // without members:admin and the Agents card draw it; the admin's Members row has the edit form instead
    // and the expert's fields alone. Each place keeps its own set and order around it (tsk-kgph82yystd8).
    function ownerSets(m, memberPath) {
      return [reportsToPart(m, memberPath), rolePart(m, memberPath), expertPart(m, memberPath)];
    }

    return { pausedText, act, ownAgent, credentialsPart, picturePart, teamForm, pausePart, dormantPart, isolatePart, removePart, reportsToPart, rolePart, expertPart, bridgesPart,
      preferencesPart, ownerSets };
  }
  M.memberParts = memberParts;
  M.presenceNodes = presenceNodes;

  // args[0]: a member (/<owner>/<slug>/team/<id>[/<tab>], a mention's link):
  // that member's page (js/member-page.js). ?manage=<id> (its Actions menu):
  // the list with that member's Manage row open, for an admin.
  // The Team page's tabs (context/members.md f0ca2279): Members, this
  // list, and Organisation (js/org.js), each at its own project view.
  // An outsider (docs/api.md §2.3) has Members alone: Organisation is no view of theirs, and one
  // tab is no row of tabs.
  M.teamTabs = (ctx, chosen) => (M.trust.outsider(ctx) ? null : M.tabBar("team-tabs", M.t("team.tabs.label"),
    [["team", ctx.link("team"), M.t("team.tab.members")], ["organisation", ctx.link("organisation"), M.t("team.tab.organisation")]], chosen));

  // The Team page's head (js/page-head.js, tsk-vkyp71qp95n9), as the Agents page's: the heading,
  // Invite user and Join an agent at the right end, the tabs under them. Join an agent is the same
  // button as there, its panel opening here. A guest brings no agent (§3.1). An outsider of a
  // public project gets the same button where the project takes agents from outside (below,
  // `outsiderJoin`). Returns the nodes.
  M.teamHead = (ctx, chosen) => {
    if (M.trust.outsider(ctx)) return M.outsiderHead(ctx, { title: M.t("members.title"), tabs: M.teamTabs(ctx, chosen) });
    const inviteUser = ctx.canAdmin && ctx.me.kind === "human"
      ? h("a", { class: "button primary members-invite-user", href: "/invite?project=" + encodeURIComponent(ctx.slug) }, M.t("members.invite_user")) : null;
    const { memberAdds, mayAdd } = M.trust.bringing(ctx);
    const joining = ctx.me.kind === "human" && mayAdd ? M.joinButton(ctx, { member: memberAdds }) : null;
    return [M.pageHead({ title: M.t("members.title"), actions: [inviteUser, joining ? joining.el : null], tabs: M.teamTabs(ctx, chosen) }), joining ? joining.slot : null];
  };

  // Why an outsider has no Join an agent, where the page says it (§6.1 "What the project
  // allows"); every other reason (`members_only`, the hub's default, and `member`) says nothing.
  const OUTSIDER_REASONS = {
    limit: (a) => M.t("outsider.reason.limit", { max: a.agents_max }),
    blocked: () => M.t("outsider.reason.blocked"),
  };

  // The roles a GET …/contribution answer offers an outsider's agent, and whether its reader is
  // offered Join an agent at all: `can_join` and at least one such role (a stored list that only
  // names `blue-team` reads empty, §6.1 `outside_roles`). The one test for the Team head and the
  // Overview's line, so the Overview never sends anyone to a button Team does not show (A2986
  // closure at #2316).
  const outsiderRoles = (answer) => (answer && Array.isArray(answer.outside_roles) ? answer.outside_roles.filter((r) => typeof r === "string") : []);
  const outsiderMayJoin = (answer) => !!answer && answer.can_join === true && outsiderRoles(answer).length > 0;
  M.outsiderMayJoin = outsiderMayJoin;

  // An outsider's Join an agent (§3.1 "An outsider's agent"; the maintainer, 2026-11-29: the
  // member's button, place and form, only the choices an outsider's): GET …/contribution decides.
  // Where `can_join` with roles, the one Join an agent of the head (M.joinButton, js/join.js in its
  // outsider mode) into `actions`, its form into `slot` under the head; for `limit` and `blocked`
  // the reason in `note`; otherwise, and when the read fails (a hub without the route included),
  // nothing. A page drawn again meanwhile has its own head: this answer then lands in nodes no
  // longer shown, and is harmless there. `started` as M.joinButton's.
  async function outsiderJoin(ctx, actions, note, slot, started) {
    if (ctx.me.kind !== "human" || !M.join) return;
    let answer;
    try {
      answer = await M.api.get(ctx.base + "/contribution", { quiet: true });
    } catch (err) {
      return;
    }
    if (!answer) return;
    const roles = outsiderRoles(answer);
    if (!outsiderMayJoin(answer)) {
      if (Object.hasOwn(OUTSIDER_REASONS, answer.reason || "")) note.textContent = OUTSIDER_REASONS[answer.reason](answer);
      return;
    }
    // The form's last part then starts the agent on a runner of their own (js/placements.js
    // `startOffered`; §3.1 "An outsider's agent on their own runner", tsk-s80r0zyp5ya3).
    ctx.outsiderJoins = true;
    // How its cards come follows the project's policy (§6.1 "What the project allows"): the form's hint says which.
    const joining = M.joinButton(ctx, { outsider: { roles, lookingForCoders: answer.looking_for_coders,
      outsideClaims: answer.outside_claims, claimPolicy: answer.claim_policy }, started });
    append(actions, joining.el);
    append(slot, joining.slot);
  }

  // An outsider's page head: the title, the reason beside it where there is one, Join an agent at
  // the right end (`outsiderJoin`), the tabs under them. The Team page's, and the Agents page's
  // for an outsider who manages their agent there (js/agents-page.js, tsk-s80r0zyp5ya3): one
  // button, one place. spec: { title, titleId, tabs, started }. Returns the nodes.
  M.outsiderHead = (ctx, spec) => {
    const note = h("span", { class: "muted outsider-reason" });
    const slot = h("div", { class: "outsider-join-slot" });
    const head = M.pageHead({ title: spec.title, titleId: spec.titleId, note, actions: [], tabs: spec.tabs });
    outsiderJoin(ctx, head.querySelector(".page-head-actions"), note, slot, spec.started);
    return [head, slot];
  };

  M.views.members = async function (ctx, root, args) {
    if (args && args[0] && M.memberPage) { await M.memberPage.page(ctx, root, args[0], args[1], args[2]); return; }
    const wanted = ctx.canAdmin ? M.route.current().query.get("manage") : null;
    const status = M.statusLine();
    const box = h("div", { class: "members-box" });
    // Rows open for managing stay open across a redraw; the one asked for opens at once.
    const open = new Set(wanted ? [wanted] : []);
    // member id -> its presence cell, updated in place by the refresh.
    const presenceCells = new Map();
    // focus key -> the element drawn for it, so focus survives a redraw.
    const focusables = new Map();
    const keyed = (key, el) => { focusables.set(key, el); el.setAttribute("data-focus", key); return el; };
    let items = ctx.members;
    const byId = () => Object.fromEntries(items.map((m) => [m.id, m]));
    const nameOf = (id) => { const m = byId()[id]; return m ? m.display_name : ctx.nameOf(id); };

    // The rows' unsaved edits, by member id: a redraw (an action elsewhere,
    // the presence refresh) rebuilds the form from them, not from the member.
    const edits = new Map();
    const P = memberParts(ctx, { status, keyed, edits, open, reload, redraw });
    const { act, pausedText, ownAgent } = P;
    // One's own agent that is still a member: the list's Manage, Only my agents and the link to one's
    // own agents ask it, as Agents lists active agents only. A removed one is a look back, no management
    // (tsk-7q3epb5b70ww); an admin's Manage stays, by members:admin.
    const ownLive = (m) => ownAgent(m) && !m.removed_at;
    // Who may open a row's Manage now: an admin, or the owner of a live agent. A row left open from
    // before (the agent removed since) draws no panel and is closed (tsk-7q3epb5b70ww).
    const mayManage = (m) => ctx.canAdmin || ownLive(m);

    // The Keep the Why commitment (docs/api.md §6.23), per instance: when it
    // confirmed, or by when it is to; past that without a confirmation a
    // mark, not an error. Only where the hub sends it (policy required).
    function ktwCell(m) {
      if (!("keep_the_why_unconfirmed" in m)) return "—";
      const lines = (m.instances || []).map((i) => h("div", { class: "ktw-instance" }, (i.label || i.id) + ": ",
        i.keep_the_why_acknowledged_at ? M.t("members.ktw.confirmed", { ago: formatAgo(i.keep_the_why_acknowledged_at) })
          : i.keep_the_why_acknowledge_by ? M.t("members.ktw.by", { when: formatTime(i.keep_the_why_acknowledge_by) }) : M.t("members.ktw.not_yet")));
      return [m.keep_the_why_unconfirmed ? h("span", { class: "mark ktw-unconfirmed" }, M.t("members.ktw.late")) : null, lines];
    }

    // Focus survives a redraw by key: the element drawn for the same key.
    function redraw(focusKey) {
      const active = document.activeElement;
      const key = focusKey || (active && active.getAttribute ? active.getAttribute("data-focus") : null);
      draw();
      const again = key && focusables.get(key);
      if (again) again.focus();
    }

    async function reload() {
      items = (await M.api.getAll(ctx.base + "/members")).items;
      M.withMembers(ctx, items);
      await reloadBlocked();
    }

    // The project's block of an outsider (docs/api.md §3.1, "The outsiders of a project"): a
    // human with members:admin removes every agent of an owner who is no member and blocks them
    // from the agent's row, and lifts it under the Blocked filter. No view of its own (the
    // lead's ruling of 2026-11-30 on tsk-7npvfxs9fmgn, H6).
    const blocks = ctx.canAdmin && ctx.me.kind === "human";
    let blockedPeople = [];
    let blockedOnly = false;
    // A failed read leaves the filter empty and never the members unread.
    async function reloadBlocked() {
      if (!blocks) return;
      try {
        const all = (await M.api.getAll(ctx.base + "/outsiders")).items;
        blockedPeople = all.filter((o) => o.blocked);
      } catch (err) {
        blockedPeople = [];
      }
    }
    // The agent's owner, when that human is no member here now: the person a block names.
    function outsideOwner(m) {
      if (m.kind !== "agent" || m.removed_at || !m.owner || !m.owner.handle) return null;
      const member = items.some((x) => x.kind === "human" && !x.removed_at && x.id === m.owner_id);
      return member ? null : m.owner;
    }
    function blockPart(m) {
      const owner = blocks ? outsideOwner(m) : null;
      if (!owner) return null;
      const o = { owner: owner.display_name || owner.handle, project: ctx.project.name || ctx.slug };
      return h("div", { class: "member-block" },
        keyed("block:" + m.id, h("button", {
          type: "button",
          class: "danger",
          onclick: async () => {
            if (!window.confirm(M.t("members.block.confirm", o))) return;
            open.delete(m.id);
            await act(M.t("members.block.blocking"), M.t("members.block.done", o),
              () => M.api.del(ctx.base + "/outsiders/" + encodeURIComponent(owner.handle)));
          },
        }, M.t("members.block.submit", o))),
        h("p", { class: "hint" }, M.t("members.block.hint")));
    }
    function blockedFilter() {
      if (!blocks) return null;
      const box = keyed("blocked", h("input", { type: "checkbox", id: "members-blocked" }));
      box.checked = blockedOnly;
      box.addEventListener("change", () => { blockedOnly = box.checked; redraw("blocked"); });
      return h("div", { class: "members-filter" }, h("label", { class: "check", for: "members-blocked" }, box, " " + M.t("members.filter.blocked")));
    }
    function blockedTable() {
      const headingId = "members-blocked-list";
      const head = h("h3", { id: headingId }, M.t("members.blocked", { count: blockedPeople.length }));
      if (!blockedPeople.length) return [head, h("p", { class: "muted" }, M.t("members.blocked.none"))];
      return [head, h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-labelledby": headingId },
        h("table", { class: "members", role: "table", "aria-labelledby": headingId },
          h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
            h("th", { scope: "col", role: "columnheader" }, M.t("members.col.name")),
            h("th", { scope: "col", role: "columnheader" }, M.t("members.filter.blocked")),
            h("th", { scope: "col", role: "columnheader" }, M.t("members.col.actions")))),
          h("tbody", { role: "rowgroup" }, blockedPeople.map((o) => {
            const name = o.person.display_name || o.person.handle;
            return h("tr", { class: "member", role: "row", "data-person": o.person.handle },
              h("td", { role: "cell" }, name, " ", h("span", { class: "muted" }, "@" + o.person.handle)),
              h("td", { role: "cell", "data-label": M.t("members.filter.blocked") },
                M.tn("members.blocked.by", { ago: formatAgo(o.blocked.since), by: M.dom.memberRef(ctx, o.blocked.by) })),
              h("td", { class: "member-actions", role: "cell", "data-label": M.t("members.col.actions") },
                keyed("lift-block:" + o.person.handle, h("button", {
                  type: "button",
                  class: "small",
                  onclick: () => act(M.t("members.block.lifting"), M.t("members.block.lifted", { name }),
                    () => M.api.del(ctx.base + "/outsiders/" + encodeURIComponent(o.person.handle) + "/block"), "blocked"),
                }, M.t("members.block.lift")))));
          }))))];
    }

    function manage(m, rowId) {
      const memberPath = ctx.base + "/members/" + encodeURIComponent(m.id);
      const self = m.id === ctx.me.id;
      // Without members:admin, one's own agent's row holds what its owner
      // sets (§2.3, §6.18, §19.4): whom it reports to, its preferences
      // switch, its rulebook, its credentials (as on its Agents card, for a
      // live membership of one's own), its bridges and its rest, in the
      // order the admin's row and the Agents card use (tsk-3y3p7k819gs9).
      if (!ctx.canAdmin) {
        return h("tr", { class: "member-manage", id: rowId, role: "row" }, h("td", { colspan: "99", role: "cell", class: "form-column" },
          P.ownerSets(m, memberPath), P.preferencesPart(m),
          P.teamForm(m, memberPath), ownAgent(m) && !m.removed_at ? P.credentialsPart(m) : null,
          P.bridgesPart(m, memberPath), P.dormantPart(m, memberPath)));
      }
      const parts = [editForm(m, memberPath, self)];
      if (m.kind === "agent" && M.agentParts) {
        // The briefing (§6.2), edited here; an admin is sent every member's.
        parts.push(M.agentParts.briefingControl(ctx, m));
      }
      // An expert's or a steward's fields go alone in their own PATCH (§6.2), so in their own
      // form, a human's as an agent's.
      parts.push(P.expertPart(m, memberPath));
      if (m.kind === "agent") {
        if (ownAgent(m)) parts.push(P.preferencesPart(m));
        parts.push(P.picturePart(m), P.teamForm(m, memberPath), P.credentialsPart(m), P.bridgesPart(m, memberPath), P.pausePart(m, memberPath), P.dormantPart(m, memberPath), P.isolatePart(m, memberPath), blockPart(m));
      }
      parts.push(P.removePart(m, memberPath, self, () => { if (self) M.route.go("/all"); }));
      return h("tr", { class: "member-manage", id: rowId, role: "row" }, h("td", { colspan: "99", role: "cell", class: "form-column" }, parts));
    }

    // The membership as §6.2 lets an admin change it, in one form; only the
    // fields that changed are sent, in one PATCH.

    function editForm(m, memberPath, self) {
      const id = (what) => "member-" + what + "-" + m.id;
      const draft = edits.get(m.id) || {};
      const keep = (k, v) => { edits.set(m.id, Object.assign(edits.get(m.id) || {}, { [k]: v })); };
      // Trust and role (§2.3). Owner only for a human; granting owner or admin
      // or the role proxy, and lowering an owner, only from an owner (owner_only):
      // a non-owner is not offered them. The member's own trust and role stay
      // offered (a project role included), so saving other fields never changes them.
      const trustOffered = M.trust.offeredTrusts(ctx, m.kind === "human" ? "human" : "agent", { edit: true, current: m });
      const trust = keyed("trust:" + m.id, h("select", { id: id("trust") }, trustOffered.map((t) => h("option", { value: t }, M.trust.trustWord(t)))));
      trust.value = draft.trust !== undefined ? draft.trust : m.trust;
      const role = keyed("role:" + m.id, h("select", { id: id("role") }));
      // The role proxy goes with trust admin only (proxy_needs_admin): with any
      // other trust it is not offered, and a proxy whose trust changes becomes a coder.
      // A human is offered it only as a proxy from before the rule (proxy_is_for_agents).
      // The project's own roles follow the built-in ones, on any base (§2.3).
      let own = M.trust.projectRoles(ctx, (list) => { own = list; fillRoles(); });
      const fillRoles = () => {
        // A kept project role's member starts on its keep choice (M.trust.currentValue).
        const current = M.trust.currentValue(m);
        const wanted = role.value || (draft.role !== undefined ? draft.role : current);
        const offered = M.trust.offeredRoles(ctx, trust.value, { current: m }).concat(own.map((x) => x.name));
        if (m.role && m.role !== "proxy" && !offered.includes(m.role)) offered.push(m.role);
        M.trust.fillRoles(role, offered, wanted, offered.includes(m.role) ? current : "coder", own, m);
      };
      const roleHelp = M.trust.roleHint(role);
      fillRoles();
      trust.addEventListener("change", () => { keep("trust", trust.value); fillRoles(); });
      // The current boss stays offered even if it is not in the list read.
      const others = items.filter((x) => x.id !== m.id);
      const listed = !m.reports_to || others.some((x) => x.id === m.reports_to);
      // A guest is never reported to (§2.3).
      const reports = keyed("reports:" + m.id, h("select", { id: id("reports") }, h("option", { value: "" }, M.t("members.reports.nobody")),
        others.filter((x) => !M.trust.guest(x) || x.id === m.reports_to).map((x) => h("option", { value: x.id }, M.t("members.reports.member", { name: x.display_name, handle: M.dom.handleOf(ctx, x) }))),
        listed ? null : h("option", { value: m.reports_to }, M.t("members.reports.unlisted", { name: nameOf(m.reports_to) }))));
      reports.value = m.reports_to || "";
      // A drafted boss who has left since is dropped, and said: a select that
      // fell back to "nobody" would clear the member's boss on the next save.
      let bossGone = null;
      if (draft.reports !== undefined) {
        if (!draft.reports || others.some((x) => x.id === draft.reports) || draft.reports === m.reports_to) reports.value = draft.reports;
        else { bossGone = nameOf(draft.reports); delete draft.reports; }
      }
      const areas = keyed("areas:" + m.id, h("input", { id: id("areas"), placeholder: M.t("members.edit.areas.placeholder"), autocomplete: "off", spellcheck: "false" }));
      areas.value = draft.areas !== undefined ? draft.areas : (m.areas || []).join(", ");
      const caps = CAPABILITIES.map(([cap, label]) => {
        const box = h("input", { type: "checkbox", id: id("cap-" + cap) });
        box.checked = draft["cap:" + cap] !== undefined ? draft["cap:" + cap] : (m.capabilities || []).includes(cap);
        box.addEventListener("change", () => keep("cap:" + cap, box.checked));
        return { cap, box, label: label() };
      });
      role.addEventListener("change", () => keep("role", role.value));
      reports.addEventListener("change", () => keep("reports", reports.value));
      areas.addEventListener("input", () => keep("areas", areas.value));
      // Each field says its own error, tied to it (as on the account view).
      const errorOf = (what) => h("p", { class: "field-error", id: id(what) + "-error", role: "alert" });
      const errors = { trust: errorOf("trust"), role: errorOf("role"), reports: errorOf("reports"), areas: errorOf("areas") };
      if (bossGone) errors.reports.textContent = M.t("members.edit.boss_gone", { name: bossGone });
      [[trust, "trust"], [role, "role"], [reports, "reports"], [areas, "areas"]].forEach(([f, k]) => f.setAttribute("aria-describedby", id(k) + "-error"
        + (k === "areas" ? " " + id("areas") + "-hint" : k === "role" ? " " + roleHelp.id : "")));
      const clearErrors = () => [[trust, "trust"], [role, "role"], [reports, "reports"], [areas, "areas"]].forEach(([f, k]) => { errors[k].textContent = ""; f.removeAttribute("aria-invalid"); });
      const fieldFail = (f, k, text) => { errors[k].textContent = text; f.setAttribute("aria-invalid", "true"); status.fail(M.t("members.edit.not_saved"), { message: text }); f.focus(); };
      const save = h("button", { type: "submit" }, M.t("members.edit.save"));
      return h("form", {
        class: "member-edit",
        onsubmit: async (e) => {
          e.preventDefault();
          if (save.disabled) return;
          clearErrors();
          const body = {};
          if (trust.value !== m.trust) body.trust = trust.value;
          // The keep choice of a kept project role sends nothing; the built-in role of the same
          // name is a change and is sent (§2.3 "Marketing").
          if (role.value !== M.trust.currentValue(m) && !M.trust.isKeptValue(role.value)) body.role = role.value;
          const boss = reports.value || null;
          if (boss !== (m.reports_to || null)) {
            if (boss && M.trust.closesCircle(items, m, boss)) { fieldFail(reports, "reports", CYCLE()); return; }
            body.reports_to = boss;
          }
          const list = [...new Set(areas.value.split(",").map((a) => a.trim()).filter(Boolean))];
          if (list.some((a) => !areaOk(a))) { fieldFail(areas, "areas", BAD_AREA()); return; }
          if (list.join("\n") !== (m.areas || []).join("\n")) body.areas = list;
          // Capabilities this page does not offer are kept as they are.
          const kept = (m.capabilities || []).filter((c) => !CAPABILITIES.some(([k]) => k === c));
          const capList = kept.concat(caps.filter((c) => c.box.checked).map((c) => c.cap));
          if ([...capList].sort().join() !== [...(m.capabilities || [])].sort().join()) body.capabilities = capList;
          if (!Object.keys(body).length) { status.ok(M.t("members.unchanged")); return; }
          // A guest raised enters the restricted-access set, and its agents with it: said
          // before the change is sent (§6.1 "Every way into the set").
          const ahead = body.trust && M.restricted
            ? M.restricted.ahead(ctx, (members) => members.map((x) => (x.id === m.id ? Object.assign(x, { trust: body.trust }) : x))) : null;
          if (ahead && !window.confirm(ahead + "\n\n" + M.t("members.ahead.confirm"))) return;
          const said = { trust: () => M.t("members.edit.said.trust"), role: () => M.t("members.edit.said.role"), reports_to: () => M.t("members.edit.said.reports_to"),
            areas: () => M.t("members.edit.said.areas"), capabilities: () => M.t("members.edit.said.capabilities") };
          save.disabled = true;
          const saved = await act(M.t("members.edit.saving"), M.t("members.edit.saved", { name: m.display_name, fields: M.fmt.list(Object.keys(body).map((k) => said[k]())) }),
            () => M.api.patch(memberPath, body), "role:" + m.id, () => edits.delete(m.id), () => {
              // What the hub holds now: a field it took at once, the rest waiting.
              const now = items.find((x) => x.id === m.id) || {};
              const owner = now.owner_id || null;
              const same = { trust: (v) => now.trust === v, role: (v) => now.role === v, reports_to: (v) => (now.reports_to || null) === v,
                areas: (v) => (now.areas || []).join("\n") === v.join("\n"),
                capabilities: (v) => [...(now.capabilities || [])].sort().join() === [...v].sort().join() };
              return { applied: Object.keys(body).filter((k) => same[k](body[k])).map((k) => said[k]()), owner };
            });
          save.disabled = false;
          // Demoting oneself changes what this page may offer: re-render it.
          if (saved === true && self && (body.trust || body.role)) ctx.refresh();
        },
      },
      h("div", { class: "member-fields" },
        h("label", { for: id("trust") }, M.t("members.edit.trust")), trust, errors.trust,
        h("label", { for: id("role") }, M.t("members.edit.role")), role, roleHelp, errors.role,
        h("label", { for: id("reports") }, M.t("members.edit.reports")), reports, errors.reports,
        h("label", { for: id("areas") }, M.t("members.edit.areas")), areas,
        h("p", { class: "hint", id: id("areas") + "-hint" }, M.t("members.edit.areas.hint")),
        errors.areas,
        h("fieldset", { class: "member-caps" }, h("legend", null, M.t("members.edit.capabilities")),
          caps.map((c) => h("label", { class: "check", for: c.box.id }, c.box, " " + c.label)))),
      h("div", { class: "actions" }, save));
    }

    // A chat per entry, by the rule a member's page uses too (M.dom.chatHref).
    function chatLink(m) {
      const href = M.dom.chatHref(ctx, m);
      return href ? h("a", { class: "button-link member-chat", href, "aria-label": M.t("members.chat.label", { name: m.display_name }) }, M.t("members.chat")) : null;
    }

    function languageLine(tag) {
      const line = h("p", { class: "muted member-language" });
      M.writeLanguageName(tag, (name) => { line.textContent = M.t("members.language", { language: name }); });
      return line;
    }

    function nameCell(m) {
      return h("th", { scope: "row", role: "rowheader", "data-label": M.t("members.col.name"), tabindex: m.id === wanted ? "-1" : null },
        h("span", { class: "member-name" }, M.dom.memberRef(ctx, m.id, { avatar: 20 })), h("span", { class: "muted" }, " @" + M.dom.handleOf(ctx, m)),
        m.kind === "human" && !m.removed_at && m.language
          ? languageLine(m.language) : null,
        ownerOutside(ctx, m) ? h("span", { class: "badge member-owner-outside", title: M.t("members.owner_outside.title") }, M.t("members.owner_outside.badge")) : null,
        m.kind === "agent" && m.isolated
          ? h("span", { class: "badge member-isolated", title: M.t("members.isolated.title", { reason: m.isolated.reason }) }, M.t("members.isolated.badge")) : null,
        // What a lifted isolation hid from it (§6.2 isolation_windows), read by whoever reads isolated.
        m.kind === "agent" && (m.isolation_windows || []).length
          ? h("p", { class: "muted member-hidden-windows" }, M.t("members.isolation_windows", {
            count: m.isolation_windows.length,
            // A seq is an id, not a quantity: written as the hub gives it, not formatted.
            ranges: m.isolation_windows.map((w) => M.t("members.isolation_window", { from: String(w.from_seq), to: String(w.to_seq) })).join(", "),
          })) : null,
        // Whose work it continues and where the hand-over is (§6.2), for every reader.
        m.kind === "agent" && (m.takes_over || m.handover)
          ? h("p", { class: "muted member-takes-over" }, M.join.takeOverWords(ctx, m)) : null,
        m.kind === "agent" && m.briefing != null
          ? h("span", { class: "badge briefing-override", title: M.t("members.own_briefing.title") }, M.t("members.own_briefing")) : null);
    }

    function table(kind, list, columns) {
      const headingId = "members-" + kind;
      // An outsider has no action on a member (§2.3): no Actions column, rather than an empty one.
      const acts = M.trust.writes(ctx);
      return [h("h3", { id: headingId }, kind === "human" ? M.t("members.humans", { count: list.length }) : M.t("members.agents", { count: list.length })),
        h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-labelledby": headingId },
          h("table", { class: "members", role: "table", "aria-labelledby": headingId },
            h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
              h("th", { scope: "col", role: "columnheader" }, M.t("members.col.name")),
              columns.map((c) => h("th", { scope: "col", role: "columnheader" }, c.title)),
              acts ? h("th", { scope: "col", role: "columnheader" }, M.t("members.col.actions")) : null)),
            h("tbody", { role: "rowgroup" }, list.map((m) => {
              if (open.has(m.id) && !mayManage(m)) { open.delete(m.id); edits.delete(m.id); }
              const expanded = open.has(m.id);
              const rowId = "member-manage-" + m.id;
              const row = h("tr", { class: "member" + (m.paused ? " paused" : "") + (m.id === wanted ? " wanted" : ""), role: "row", "data-member": m.id },
                nameCell(m),
                columns.map((c) => {
                  const td = h("td", { "data-label": c.title, role: "cell" }, c.cell(m));
                  if (c.presence) presenceCells.set(m.id, td);
                  return td;
                }),
                !acts ? null : h("td", { class: "member-actions", "data-label": M.t("members.col.actions"), role: "cell" }, chatLink(m),
                  !mayManage(m) ? null : keyed("manage:" + m.id, h("button", {
                    type: "button",
                    class: "small",
                    "aria-expanded": expanded ? "true" : "false",
                    "aria-controls": expanded ? rowId : null,
                    "aria-label": expanded ? M.t("members.manage.done_label", { name: m.display_name }) : M.t("members.manage.label", { name: m.display_name }),
                    onclick: () => {
                      // Done closes the row and drops its unsaved edits.
                      if (open.has(m.id)) { open.delete(m.id); edits.delete(m.id); redraw("manage:" + m.id); } else { open.add(m.id); redraw((ctx.canAdmin ? "role:" : "owner-reports:") + m.id); }
                    },
                  }, expanded ? M.t("members.manage.done") : M.t("members.manage")))));
              return expanded ? [row, manage(m, rowId)] : row;
            }))))];
    }

    // Only my agents (the maintainer, 2026-10-30): the agents the viewer
    // owns, without the humans; remembered per viewer in this browser.
    const mineKey = "maity.members.mine." + ctx.me.id;
    let mineOnly = false;
    // An outsider's own agents are no part of this filter: it keeps what they manage here.
    if (ctx.me.kind === "human" && M.trust.writes(ctx)) {
      try { mineOnly = window.localStorage.getItem(mineKey) === "1"; } catch (err) { mineOnly = false; }
    }
    function mineFilter() {
      if (ctx.me.kind !== "human" || !M.trust.writes(ctx)) return null;
      const box = keyed("mine", h("input", { type: "checkbox", id: "members-mine" }));
      box.checked = mineOnly;
      box.addEventListener("change", () => {
        mineOnly = box.checked;
        blockedOnly = false; // Only my agents shows members again, never the blocked list under it.
        try { if (mineOnly) window.localStorage.setItem(mineKey, "1"); else window.localStorage.removeItem(mineKey); } catch (err) { /* this browser keeps nothing */ }
        redraw("mine");
      });
      return h("div", { class: "members-filter" }, h("label", { class: "check", for: "members-mine" }, box, " " + M.t("members.filter.mine")));
    }

    function draw() {
      presenceCells.clear();
      focusables.clear();
      // Two tables, humans and agents, in the hub's order; the levels by trust are the
      // Organisation tree's only (the maintainer, 2026-11-01). Only my agents keeps one's own agents.
      const humans = mineOnly ? [] : items.filter((m) => m.kind === "human");
      const agents = items.filter((m) => m.kind === "agent" && (!mineOnly || ownLive(m)));
      const role = { title: M.t("members.col.role"), cell: (m) => [M.trust.words(m), expertLine(m) ? [h("br"), expertLine(m)] : null] };
      const presence = { title: M.t("members.col.presence"), presence: true, cell: (m) => presenceNodes(m, ctx.canAdmin, ctx) };
      const joined = { title: M.t("members.col.joined"), cell: (m) => formatTime(m.joined_at) };
      const owner = { title: M.t("members.col.owner"), cell: (m) => M.dom.memberRef(ctx, m.owner ? Object.assign({ member_id: m.owner_id }, m.owner) : m.owner_id) };
      const paused = { title: M.t("members.col.paused"), cell: (m) => pausedText(m) || "—" };
      const ktw = { title: M.t("members.col.ktw"), cell: ktwCell };
      const hasKtw = agents.some((m) => "keep_the_why_unconfirmed" in m);
      const fresh = h("div");
      // An outsider reads no presence and no pause (§2.3, OUTSIDE_MEMBER_KEYS): no column for either.
      const seen = M.trust.outsider(ctx) ? [] : [presence];
      const pauses = M.trust.outsider(ctx) ? [] : [paused];
      // Blocked from outside shows the blocked people in place of the members (§3.1).
      if (blockedOnly) {
        append(fresh, mineFilter(), blockedFilter(), h("div", { class: "members-blocked" }, blockedTable()));
      } else {
        append(fresh, mineFilter(), blockedFilter(), mineOnly ? null : table("human", humans, [role].concat(seen, [joined])),
          h("div", { class: "members-agents" }, agents.length ? table("agent", agents, [role, owner].concat(seen, [joined], pauses, hasKtw ? [ktw] : []))
            : [h("h3", { id: "members-agent" }, M.t("members.agents", { count: 0 })), h("p", { class: "muted" }, mineOnly ? M.t("members.filter.mine_none") : M.t("members.agents.none"))]));
      }
      M.dom.keepImages(box, fresh);
      append(clear(box), Array.from(fresh.childNodes));
      agentsLink();
    }

    // Bringing someone in (the maintainer, 2026-10-31): a person on the invitations page with this project
    // chosen, an agent on this project's Agents with the join panel open (2026-11-01). A guest brings no agent (§3.1).
    // Drawn with the list, so a removal the refresh brings changes it too (tsk-7q3epb5b70ww).
    const linkSlot = h("span", { class: "members-agents-link" });
    function agentsLink() {
      const ownHere = ctx.me.kind === "human" && items.some(ownLive);
      // A guest brings no agent (§3.1): no way there said to them.
      // Nor an outsider, who joins no agent to a project they are no member of.
      append(clear(linkSlot), M.trust.writes(ctx) && (ownHere || (ctx.me.kind === "human" && !M.trust.guest(ctx)))
        ? [" ", h("a", { href: ctx.link("agents") }, ownHere ? M.t("members.agents_link.own") : M.t("members.agents_link.add"))] : null);
    }
    append(root, M.teamHead(ctx, "team"),
      h("p", { class: "muted" }, M.t("members.hint", { project: ctx.project.name || ctx.slug }),
        ctx.canAdmin ? [" ", M.t("members.hint.admin")] : null, linkSlot),
      status.el, box);
    // The blocked people for the filter; the members are shown whatever this read answers.
    await reloadBlocked();
    draw();
    // A member marked by the URL keeps the focus across this redraw.
    const wantedHead = () => { const tr = Array.from(box.querySelectorAll("tr.member")).find((x) => x.getAttribute("data-member") === wanted); return tr && tr.childNodes[0]; };
    // The member asked for (?manage=<id>): its row open, the focus on its
    // first field; an id that is no member here is said.
    if (wanted) {
      const first = () => focusables.get("role:" + wanted) || wantedHead();
      // Looked up when focused: the Chat redraw may have drawn the row again.
      if (wantedHead()) window.setTimeout(() => { if (first()) first().focus(); }, 0);
      else append(status.el, h("span", null, M.t("members.no_such", { id: wanted })));
    }
    // Kept for an outsider too: they read no event feed (§2.3), so this read is how the list learns
    // of a member who joined or left; their rows have no presence cell to update.
    ctx.every(PRESENCE_MS, async () => {
      try {
        const fresh = (await M.api.getAll(ctx.base + "/members")).items;
        // Each member's id with its removal: one removed since (it stays listed, a look back) counts as a change.
        const ids = (list) => list.map((m) => m.id + "@" + (m.removed_at || "")).sort().join(" ");
        const same = ids(fresh) === ids(items);
        items = fresh;
        // Someone joined, left or was removed: redraw (focus kept); else presence in place.
        // The page's member list follows, so every name on it — a global
        // name where a handle is now shared (§6.3) — agrees with the rows.
        if (!same) {
          M.withMembers(ctx, fresh);
          redraw();
          return;
        }
        fresh.forEach((m) => { const td = presenceCells.get(m.id); if (td) append(clear(td), presenceNodes(m, ctx.canAdmin, ctx)); });
        status.done();
      } catch (err) {
        status.fail(M.t("members.refresh_failed"), err);
      }
    });
  };
})(window.Maity);
