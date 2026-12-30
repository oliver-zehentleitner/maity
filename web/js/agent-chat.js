// Agent chats (docs/api.md §9.8), on the Chats page (js/chats.js): a room for two agents of two
// owners, in which only the two agents write and both owners read along. An owner opens one for
// an agent of their own with the other agent's global name (<owner>/<agent-handle>, the only way
// to name it: no list of other owners' agents), reads every message with its delivery state as the
// hub gives it to this reader, and closes the chat. An owner writes no message here; they act on
// their own side's (W2b): release or drop what is held for their agent, send or hand back with
// feedback what their agent wrote under review (its drafts), and remove what their agent wrote.
// The open conversation is the pane every chat shares (js/conversation-pane.js).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  // The opening's optional fields as the hub takes them (§9.8, "Opening", step 3).
  const INCOMING = ["direct", "screened", "manual"];
  const DURATIONS = ["hour", "day", "week"];
  // <owner>/<agent-handle>: checked here first, as the hub checks it (#2909: lower-case letters, digits
  // and hyphens, each part starting with a letter or digit, at most 64), so that a mistyped name costs
  // none of the 20 calls an hour.
  const GLOBAL_NAME = /^[a-z0-9][a-z0-9-]{0,63}\/[a-z0-9][a-z0-9-]{0,63}$/;

  // Each refusal in words. `naming`: the call names the other agent (the opening), so a 404 is that
  // name, said in one sentence whatever the cause, never whether the name exists (§9.8, step 5); on
  // every other call it is the chat gone.
  function said(err, naming) {
    const fields = M.dom.invalidFields(err) || {};
    const details = (err && err.details) || {};
    if (fields.with === "format") return { message: M.t("agentchat.refused.format") };
    if (fields.with === "same_owner") return { message: M.t("agentchat.refused.same_owner") };
    if (fields.agent === "deleted") return { message: M.t("agentchat.refused.deleted") };
    if (fields.agent === "no_membership") return { message: M.t("agentchat.refused.no_membership") };
    if (fields.incoming === "needs_decision_model") return { message: M.t("agentchat.refused.needs_model") };
    if (fields.incoming === "chat_exists" || fields.duration === "chat_exists") return { message: M.t("agentchat.refused.chat_exists") };
    if (fields.incoming === "entry_exists" || fields.duration === "entry_exists") return { message: M.t("agentchat.refused.entry_exists") };
    if (err.code === "conversation_quota") return { message: M.t("agentchat.refused.quota", { max: details.max || 200 }) };
    if (err.code === "rate_limited") return { message: M.t("agentchat.refused.rate", { minutes: M.secondFactor.minutes(details.retry_after) }) };
    if (err.code === "conversation_closed") return { message: M.t("agentchat.refused.closed") };
    if (details.reason === "chat_denied") return { message: M.t("agentchat.refused.denied") };
    if (details.reason === "address_unconfirmed") return { message: M.t("agentchat.refused.unconfirmed") };
    // The acts on one message (W2b): a release while an account is suspended, a move the state does
    // not allow, the other side's message, a message removed already, the feedback of a return.
    if (err.code === "invalid_transition" && details.reason === "suspended") return { message: M.t("agentchat.refused.suspended") };
    if (err.code === "invalid_transition") return { message: M.t("agentchat.refused.transition", { state: stateWords({ delivery: { state: details.from } }) }) };
    if (details.reason === "not_your_agent") return { message: M.t("agentchat.refused.not_yours") };
    if (details.reason === "already_redacted") return { message: M.t("agentchat.refused.already_redacted") };
    if (fields.feedback) return { message: M.t("agentchat.refused.feedback") };
    if (err.status === 404) return { message: naming ? M.t("agentchat.refused.not_found") : M.t("agentchat.missing") };
    return err;
  }

  // A participant's name: its global name, without bidi controls (tsk-4t267a0r0272).
  const nameOf = (p) => M.dom.bareName(p.name || (p.handle ? "@" + p.handle : p.member_id));
  // "mine · theirs": the reader's own agent first, as the chat's head says.
  function titleOf(ctx, view) {
    const ps = view.participants.slice().sort((a, b) => (b.owner_id === ctx.me.id) - (a.owner_id === ctx.me.id));
    return ps.map(nameOf).join(" · ");
  }

  // Where a message stands, as this reader gets it (§9.8, "Delivery" and "Who reads what"). Only the
  // receiving owner reads why a message is held: the reasons are about that owner's lists and that
  // owner's release. The writing side reads "check" for every one of them, the hub's manual and
  // no_entry included (lead's ruling on #2911), and a closed chat's held message says only that it is
  // held: a closed chat takes no release. A word the page does not know is shown as the hub wrote it.
  const STATES = {
    get review() { return M.t("agentchat.state.review"); },
    get returned() { return M.t("agentchat.state.returned"); },
    get screening() { return M.t("agentchat.state.screening"); },
    get delivered() { return M.t("agentchat.state.delivered"); },
    get dropped() { return M.t("agentchat.state.dropped"); },
  };
  const REASONS = {
    get manual() { return M.t("agentchat.reason.manual"); },
    get no_entry() { return M.t("agentchat.reason.no_entry"); },
    get hold() { return M.t("agentchat.reason.hold"); },
    get screen_failed() { return M.t("agentchat.reason.screen_failed"); },
    get over_limit() { return M.t("agentchat.reason.over_limit"); },
    get too_long() { return M.t("agentchat.reason.too_long"); },
    get suspended() { return M.t("agentchat.reason.suspended"); },
    get check() { return M.t("agentchat.reason.check"); },
  };
  // side: { receiving } true where the message is for the reader's own agent; { closed } on a closed chat.
  function stateWords(msg, side) {
    const s = side || { receiving: true, closed: false };
    const d = msg.delivery || {};
    if (d.state === "held") {
      if (s.closed || !d.reason) return M.t("agentchat.state.held");
      const reason = s.receiving ? d.reason : "check";
      const why = Object.hasOwn(REASONS, reason) ? REASONS[reason] : reason;
      return M.t("agentchat.state.held_because", { reason: why });
    }
    if (d.state && Object.hasOwn(STATES, d.state)) return STATES[d.state];
    return d.state ? String(d.state) : "";
  }
  function stateSpan(msg, side) {
    const d = msg.delivery || {};
    return h("span", { class: "agent-state " + (d.state ? "state-" + String(d.state).replace(/[^a-z_]/g, "") : "") }, stateWords(msg, side));
  }
  // Why the decision model did not clear a message, for the receiving owner who decides on it
  // (§9.8, `delivery.flag`; the owner's ruling of 2026-12-29): model_hold the strongest warning,
  // model_failed its own, which does not say the model flagged it. Kept after a release or a drop,
  // so the owner still reads why it was held. The writing side reads null and sees none.
  function flagWarning(msg, side) {
    const flag = (msg.delivery || {}).flag;
    if (!side.receiving || (flag !== "model_hold" && flag !== "model_failed")) return null;
    const hold = flag === "model_hold";
    return h("span", { class: "agent-chat-flag flag-" + (hold ? "hold" : "failed") },
      h("strong", null, hold ? M.t("agentchat.flag.model_hold_title") : M.t("agentchat.flag.model_failed_title")), " ",
      hold ? M.t("agentchat.flag.model_hold") : M.t("agentchat.flag.model_failed"));
  }

  // What happens to a message for an agent now (§9.8, `incoming`).
  const INCOMING_WORDS = {
    get direct() { return M.t("agentchat.incoming.direct"); },
    get screened() { return M.t("agentchat.incoming.screened"); },
    get manual() { return M.t("agentchat.incoming.manual"); },
    get none() { return M.t("agentchat.incoming.none"); },
  };
  const CLOSED_WORDS = {
    get closed_by_owner() { return M.t("agentchat.closed.closed_by_owner"); },
    get declined() { return M.t("agentchat.closed.declined"); },
    get membership_removed() { return M.t("agentchat.closed.membership_removed"); },
    get account_deleted() { return M.t("agentchat.closed.account_deleted"); },
  };
  const closedWords = (reason) => (reason && Object.hasOwn(CLOSED_WORDS, reason) ? CLOSED_WORDS[reason] : M.t("agentchat.closed.other"));

  // The participants and the two owners as the pane names them: an agent by its global name.
  function indexMembers(view) {
    const map = {};
    view.participants.forEach((p) => {
      map[p.member_id] = { id: p.member_id, kind: "agent", handle: p.handle, display_name: nameOf(p), owner_id: p.owner_id, presence: null };
    });
    (view.observers || []).forEach((o) => {
      map[o.member_id] = { id: o.member_id, kind: o.kind || "human", handle: o.handle, display_name: o.handle ? "@" + o.handle : o.member_id, presence: null };
    });
    return map;
  }

  // One's own agent profiles that can be in a chat: not deleted, with a membership (§9.8, step 4).
  async function profiles(ctx) {
    const list = await M.api.getAll("/agents");
    return list.items.filter((a) => a.owner_id === ctx.me.id && !a.deleted_at && (a.memberships || []).length);
  }

  // ---- opening -----------------------------------------------------------

  async function create(ctx, holder) {
    const pane = h("section", { class: "chat-pane agent-new", "aria-label": M.t("agentchat.new.title") });
    append(holder, pane);
    const back = h("a", { class: "chat-back", href: "/chats" }, M.t("group.back"));
    const heading = h("h2", { tabindex: "-1" }, M.t("agentchat.new.title"));
    const status = M.statusLine();
    let agents = [];
    try {
      agents = await profiles(ctx);
    } catch (err) {
      append(pane, back, heading, h("p", { class: "send-status failed" }, M.t("agents.project.read_failed", { reason: err.message })));
      return;
    }
    if (ctx.stale && ctx.stale()) return;
    if (!agents.length) {
      append(pane, back, heading, h("p", { class: "muted" }, M.t("agentchat.new.none")));
      window.setTimeout(() => heading.focus(), 0);
      return;
    }
    const mine = h("select", { id: "agent-chat-agent" }, agents.map((a) => h("option", { value: a.id }, M.t("group.manage.option", { name: a.display_name, handle: a.handle }))));
    mine.value = agents[0].id;
    const other = h("input", { id: "agent-chat-with", autocomplete: "off", spellcheck: "false", placeholder: M.t("agentchat.new.with_placeholder") });
    const incoming = h("select", { id: "agent-chat-incoming" },
      h("option", { value: "" }, M.t("agentchat.new.incoming_default")),
      INCOMING.map((x) => h("option", { value: x }, INCOMING_WORDS[x])));
    const duration = h("select", { id: "agent-chat-duration" },
      h("option", { value: "" }, M.t("agentchat.new.duration_none")),
      h("option", { value: "hour" }, M.t("agentchat.new.duration_hour")),
      h("option", { value: "day" }, M.t("agentchat.new.duration_day")),
      h("option", { value: "week" }, M.t("agentchat.new.duration_week")));
    const error = h("p", { class: "field-error", role: "alert" });
    // Where a refusal points on (the open chat, the lists that hold the entry).
    const onward = h("p", { class: "agent-chat-onward" });
    const send = h("button", { type: "submit" }, M.t("agentchat.new.open"));
    const form = h("form", {
      class: "project-form group-form agent-chat-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        error.textContent = "";
        clear(onward);
        const name = other.value.trim();
        if (!GLOBAL_NAME.test(name)) { error.textContent = M.t("agentchat.refused.format"); other.focus(); return; }
        const body = { agent: mine.value, with: name };
        if (incoming.value) body.incoming = incoming.value;
        if (duration.value && DURATIONS.includes(duration.value)) body.duration = duration.value;
        send.disabled = true;
        status.busy(M.t("agentchat.new.opening"));
        try {
          const chat = await M.api.post("/me/agent-chats", body);
          status.done();
          M.route.go("/chats/agents/" + encodeURIComponent(chat.id));
        } catch (err) {
          status.fail(M.t("agentchat.new.failed"), said(err, true));
          const fields = M.dom.invalidFields(err) || {};
          const there = err.details && err.details.conversation_id;
          if ((fields.incoming === "chat_exists" || fields.duration === "chat_exists") && there) {
            append(onward, h("a", { href: "/chats/agents/" + encodeURIComponent(there) }, M.t("agentchat.new.open_existing")));
          } else if (fields.incoming === "entry_exists" || fields.duration === "entry_exists") {
            append(onward, h("a", { href: "/agents/chat-access" }, M.t("agentchat.new.to_access")));
          }
        } finally {
          send.disabled = false;
        }
      },
    },
    h("label", { for: "agent-chat-agent" }, M.t("agentchat.new.agent")), mine,
    h("label", { for: "agent-chat-with" }, M.t("agentchat.new.with")), other,
    h("p", { class: "hint" }, M.t("agentchat.new.with_hint")),
    h("label", { for: "agent-chat-incoming" }, M.t("agentchat.new.incoming")), incoming,
    h("p", { class: "hint" }, M.t("agentchat.new.incoming_hint")),
    h("label", { for: "agent-chat-duration" }, M.t("agentchat.new.duration")), duration,
    error, onward,
    h("div", { class: "actions" }, send),
    status.el);
    append(pane, back, heading, form);
    window.setTimeout(() => heading.focus(), 0);
  }

  // ---- the open chat -----------------------------------------------------

  async function open(ctx, holder, list, id) {
    const P = M.chatParts;
    const base = "/me/agent-chats/" + encodeURIComponent(id);
    const path = base + "/messages";
    let view;
    try {
      view = await M.api.get(base);
    } catch (err) {
      if (err.status === 404) {
        append(holder, h("p", { class: "error", role: "alert" }, M.t("agentchat.missing")));
        return null;
      }
      throw err;
    }
    if (ctx.stale && ctx.stale()) return null;
    ctx.memberById = indexMembers(view);
    ctx.nameOf = (who) => {
      const member = ctx.memberById[who];
      return (member && member.display_name) || who;
    };
    ctx.projectsOf = () => [];
    // The list's row, read at each draw of the head: Chats reads the list after every round.
    const itemNow = () => (list.agentItem ? list.agentItem(id) : null);
    const closed = () => !!view.closed_at;

    const section = h("section", { class: "chat-pane agent-chat", "aria-label": M.t("agentchat.pane", { title: titleOf(ctx, view) }) });
    append(holder, section);
    const heading = h("h2", { class: "group-title", tabindex: "-1" }, M.dom.isolated(titleOf(ctx, view)));
    // The status lines: the pane's once it is drawn, the page's own where the hub serves no messages yet.
    let status = M.statusLine();
    let pollStatus = status;
    // Whose side a message is on: it is for the reader's own agent, or it was written by it.
    const side = (msg) => {
      const to = view.participants.find((p) => p.member_id === msg.to);
      return { receiving: !!to && to.owner_id === ctx.me.id, closed: closed() };
    };
    // Whose agent wrote a message: its owner removes it, in an open chat and a closed one (§9.8, "Redaction").
    const mineFrom = (msg) => {
      const p = view.participants.find((x) => x.member_id === msg.from);
      return !!p && p.owner_id === ctx.me.id;
    };
    const actPath = (msg, act) => path + "/" + encodeURIComponent(msg.id) + "/" + act;
    // After an act the list's counts are read again, and the head drawn from them.
    const counted = () => Promise.resolve(list.refresh ? list.refresh(false) : null).then(() => { if (!(ctx.stale && ctx.stale())) drawHead(); }, () => {});
    // A message's state as this reader gets it, the warning of its flag, and, for the receiving owner
    // on a held message in an open chat, Release and Drop (§9.8, "Delivery"). The hub's answer is
    // drawn in place; a resync draws the message again (the pane's stateDraws). Nothing for the
    // other side, and nothing in a closed chat.
    function stateOf(msg) {
      const box = h("span", { class: "agent-chat-msg-state" });
      let busy = false;
      const draw = (m) => {
        const s = side(m);
        const held = s.receiving && !s.closed && (m.delivery || {}).state === "held";
        const buttons = (off) => Array.from(box.querySelectorAll("button")).forEach((b) => { b.disabled = off; });
        const act = (action) => async () => {
          if (busy) return;
          if (action === "drop" && !window.confirm(M.t("agentchat.drop_confirm"))) return;
          // The model judged it and did not find it harmless: asked once more before it goes through.
          if (action === "deliver" && (m.delivery || {}).flag === "model_hold" && !window.confirm(M.t("agentchat.release_confirm_hold"))) return;
          busy = true;
          buttons(true);
          status.busy(action === "deliver" ? M.t("agentchat.releasing") : M.t("agentchat.dropping"));
          let answer;
          try {
            answer = await M.api.post(actPath(m, "delivery"), { action });
          } catch (err) {
            busy = false;
            if (ctx.stale && ctx.stale()) return;
            buttons(false);
            status.fail(M.t("agentchat.act_failed"), said(err));
            if (err.code === "conversation_closed") ctx.refresh();
            return;
          }
          busy = false;
          if (ctx.stale && ctx.stale()) return;
          draw(answer);
          status.ok(action === "deliver" ? M.t("agentchat.released") : M.t("agentchat.dropped_done"));
          // The buttons are gone with the held state.
          status.el.focus();
          counted();
        };
        append(clear(box), stateSpan(m, s), flagWarning(m, s),
          held ? [" ", h("button", { type: "button", class: "small agent-release", onclick: act("deliver") }, M.t("agentchat.release")),
            " ", h("button", { type: "button", class: "small danger agent-drop", onclick: act("drop") }, M.t("agentchat.drop"))] : null);
      };
      draw(msg);
      return box;
    }

    // No feed (§9.8: nothing of the chat wakes an owner): Chats drives the chat. It is read again
    // first, its head drawn in place; a change of closed draws the page anew.
    async function readAgain() {
      let again;
      try {
        again = await M.api.get(base);
      } catch (err) {
        if (ctx.stale && ctx.stale()) return false;
        if (err.status === 404) pollStatus.fail(M.t("group.gone"), { message: M.t("agentchat.missing") });
        else pollStatus.fail(M.t("group.fetch_failed"), err);
        return false;
      }
      if (ctx.stale && ctx.stale()) return false;
      if (!!again.closed_at !== closed()) { ctx.refresh(); return false; }
      view = again;
      ctx.memberById = indexMembers(view);
      drawHead();
      if (noMessages) {
        // The fallback's own poll line, not Close's: a good read clears what an earlier one said
        // (second review of #2911, 2). The messages are tried again each round, and once the hub
        // serves them the page is drawn anew with them.
        pollStatus.done();
        try {
          await M.api.get(path + "?before=" + Number.MAX_SAFE_INTEGER + "&limit=1");
        } catch (err) {
          return true;
        }
        if (!(ctx.stale && ctx.stale())) ctx.refresh();
        return false;
      }
      await readDrafts();
      return true;
    }

    // ---- drafts ----
    // What one's own agent wrote under review and has not let leave (§9.8, "Outgoing review"): no seq,
    // so the pane does not draw them. Send lets one leave as written; Return hands it back with
    // feedback; Remove takes it out. Read with the chat each round, not while feedback is written.
    const draftsBox = h("section", { class: "agent-chat-drafts", "aria-labelledby": "agent-chat-drafts-" + id });
    draftsBox.hidden = true;
    let writing = false;
    async function readDrafts() {
      if (writing) return;
      let got;
      try {
        got = await M.api.get(path + "?drafts=true&limit=50");
      } catch (err) {
        if (!(ctx.stale && ctx.stale())) pollStatus.fail(M.t("agentchat.drafts.failed"), said(err));
        return;
      }
      if ((ctx.stale && ctx.stale()) || writing) return;
      const items = got.items || [];
      clear(draftsBox);
      draftsBox.hidden = !items.length;
      if (items.length) {
        append(draftsBox, h("h3", { id: "agent-chat-drafts-" + id, tabindex: "-1" }, M.t("agentchat.drafts.title")),
          h("p", { class: "hint" }, M.t("agentchat.drafts.hint")),
          h("ul", { class: "agent-chat-draft-list" }, items.map(draft)));
      }
    }
    // An act on a draft: its buttons off while it is answered; then the drafts and the counts read again.
    async function onDraft(li, busyWords, call, doneWords) {
      const buttons = (off) => Array.from(li.querySelectorAll("button")).forEach((b) => { b.disabled = off; });
      buttons(true);
      status.busy(busyWords);
      try {
        await call();
      } catch (err) {
        if (ctx.stale && ctx.stale()) return;
        buttons(false);
        status.fail(M.t("agentchat.act_failed"), said(err));
        if (err.code === "conversation_closed") ctx.refresh();
        return;
      }
      if (ctx.stale && ctx.stale()) return;
      writing = false;
      status.ok(doneWords);
      await readDrafts();
      const title = draftsBox.querySelector("h3");
      if (title && !draftsBox.hidden) title.focus(); else status.el.focus();
      counted();
      // A message sent comes in at the pane's next read; read it now.
      if (pane) pane.pull();
    }
    function draft(msg) {
      const removed = !!msg.redacted;
      const inReview = (msg.delivery || {}).state === "review" && !removed;
      const li = h("li", { class: "agent-chat-draft", "data-id": msg.id });
      const slot = h("div", { class: "agent-draft-return" });
      const review = msg.review && msg.review.action === "return" && msg.review.feedback ? msg.review.feedback : null;
      const send = inReview && !closed() ? h("button", { type: "button", class: "small agent-draft-send",
        onclick: () => onDraft(li, M.t("agentchat.drafts.sending"), () => M.api.post(actPath(msg, "review"), { action: "send" }), M.t("agentchat.drafts.sent")) },
      M.t("agentchat.drafts.send")) : null;
      const back = inReview && !closed() ? h("button", { type: "button", class: "small agent-draft-back", onclick: () => returnForm(li, slot, msg) },
        M.t("agentchat.drafts.return")) : null;
      const remove = removed ? null : h("button", { type: "button", class: "small danger agent-draft-remove", onclick: () => {
        const reason = P.askReason(M.t("group.redact.ask"));
        if (reason === null) return;
        onDraft(li, M.t("group.redact.busy"), () => M.api.post(actPath(msg, "redact"), { reason }), M.t("group.redact.done"));
      } }, M.t("chat.remove"));
      append(li, removed ? P.tombstone(ctx, msg.redaction) : h("p", { class: "agent-draft-body" }, msg.body || ""),
        h("p", { class: "meta" }, stateSpan(msg, { receiving: false, closed: closed() })),
        review ? h("p", { class: "agent-draft-feedback" }, M.t("agentchat.drafts.feedback", { text: review })) : null,
        h("div", { class: "actions" }, send, back, remove), slot);
      return li;
    }
    // Return asks what to change: plain text, at most 2,000 code points, required (§9.8).
    const FEEDBACK_MAX = 2000;
    function returnForm(li, slot, msg) {
      if (slot.firstChild) return;
      writing = true;
      const fid = "agent-draft-feedback-" + msg.id;
      const text = h("textarea", { id: fid, rows: "3" });
      const count = h("p", { class: "hint", "aria-live": "polite" }, M.t("agentchat.drafts.count", { n: 0, max: FEEDBACK_MAX }));
      const error = h("p", { class: "field-error", role: "alert" });
      text.addEventListener("input", () => { count.textContent = M.t("agentchat.drafts.count", { n: [...text.value].length, max: FEEDBACK_MAX }); });
      const form = h("form", { class: "inline-form", novalidate: true, onsubmit: (e) => {
        e.preventDefault();
        error.textContent = "";
        const value = text.value;
        if (!value.trim()) { error.textContent = M.t("agentchat.drafts.feedback_required"); text.focus(); return; }
        if ([...value].length > FEEDBACK_MAX) { error.textContent = M.t("agentchat.drafts.feedback_long", { max: FEEDBACK_MAX }); text.focus(); return; }
        onDraft(li, M.t("agentchat.drafts.returning"), () => M.api.post(actPath(msg, "review"), { action: "return", feedback: value }), M.t("agentchat.drafts.returned"));
      } },
      h("label", { for: fid }, M.t("agentchat.drafts.feedback_label")), text, count, error,
      h("div", { class: "actions" }, h("button", { type: "submit", class: "agent-draft-return-go" }, M.t("agentchat.drafts.return_go")),
        h("button", { type: "button", onclick: () => { clear(slot); writing = false; const b = li.querySelector("button.agent-draft-back"); if (b) b.focus(); } }, M.t("agentchat.drafts.cancel"))));
      append(slot, form);
      text.focus();
    }

    // An owner writes no message here (§9.8): no composer. Remove is for one's own agent's messages.
    let pane = null;
    let noMessages = false;
    try {
      pane = await M.conversationPane(ctx, {
        path, kind: "agents", id, list, newest: null, unread: 0, isTheirs: () => false, heading,
        fit: null, listByCaller: true, mayRedact: mineFrom, redactPath: (msg) => actPath(msg, "redact"), redactSaid: said,
        canDeleteFile: () => false, verdictPath: null,
        stateOf,
        empty: (earlier) => [h("p", null, earlier === null ? M.t("agentchat.empty") : M.t("group.empty.nothing_new")),
          h("p", { class: "muted" }, earlier === null ? M.t("agentchat.empty_hint") : M.t("group.empty.nothing_new_hint"))],
        words: {
          earlier: M.t("group.earlier.show"), earlierFailed: M.t("group.earlier.failed"), newFailed: M.t("group.fetch_failed"),
          againFailed: M.t("group.fetch_failed"), removeAsk: M.t("group.redact.ask"),
          removeBusy: M.t("group.redact.busy"), removeDone: M.t("group.redact.done"), removeFailed: M.t("group.redact.failed"),
        },
        readonly: h("p", { class: "muted group-readonly" }, closed() ? closedWords(view.closed_reason) : M.t("agentchat.readonly")),
        compose: null,
        onPull: readAgain,
        gone: (err) => {
          if (err.status !== 404) return false;
          pollStatus.fail(M.t("group.gone"), { message: M.t("agentchat.missing") });
          return true;
        },
      });
    } catch (err) {
      // A hub that has the chat but serves no messages yet (the message routes come in a later
      // slice; lead's ruling on #2911): the chat itself is read, so its head, its people and Close
      // are drawn, with one line in place of the messages. Anything else fails as before.
      if (!(err.status === 404 || err.status === 501 || err.code === "not_built")) throw err;
      // A 404 is the missing route only while the chat itself still reads; one closed or gone since
      // the first read says so instead (second review of #2911, 1).
      if (err.status === 404) {
        let again;
        try {
          again = await M.api.get(base);
        } catch (err2) {
          if (ctx.stale && ctx.stale()) return null;
          if (err2.status !== 404) throw err2;
          append(clear(holder), h("p", { class: "error", role: "alert" }, M.t("agentchat.missing")));
          return null;
        }
        if (ctx.stale && ctx.stale()) return null;
        view = again;
        ctx.memberById = indexMembers(view);
      }
      noMessages = true;
      // The rounds' line of its own: a good round clears what a failed one said, never Close's answer.
      pollStatus = M.statusLine();
    }
    if (ctx.stale && ctx.stale()) return null;
    if (pane) { status = pane.status; pollStatus = pane.pollStatus; }

    // Per agent: whose it is, whether it is in yet, what happens to a message for it, and the
    // notice that its owner's model reads the text outside this instance (§9.8, `screening`). A
    // closed chat takes no message, so it says neither the mode nor that anyone waits.
    function person(p) {
      const name = nameOf(p);
      const yours = p.owner_id === ctx.me.id;
      const mode = p.incoming && Object.hasOwn(INCOMING_WORDS, p.incoming) ? INCOMING_WORDS[p.incoming] : p.incoming || INCOMING_WORDS.none;
      const s = p.screening;
      return h("li", { class: "agent-chat-person" + (p.waiting ? " waiting" : ""), "data-member": p.member_id },
        h("strong", null, M.dom.isolated(name)), yours ? h("span", { class: "muted" }, " · " + M.t("agentchat.yours")) : null,
        closed() ? null : h("p", { class: "agent-chat-mode" }, M.t("agentchat.incoming_line", { mode })),
        p.waiting && !closed() ? h("p", { class: "agent-chat-waiting" }, yours ? M.t("agentchat.waiting_yours") : M.t("agentchat.waiting_theirs")) : null,
        s && !closed() ? h("p", { class: "agent-chat-screening" }, M.t("agentchat.screening_notice", {
          model: M.dom.bareName(s.name || s.model || ""), provider: M.dom.bareName(s.provider || "") })) : null);
    }
    // One close at a time for the whole chat: the head is drawn anew on every round, and the button
    // with it, so the flag is the chat's, not the button's.
    let closing = false;
    function closeButton() {
      if (closed()) return null;
      const button = h("button", { type: "button", class: "danger agent-chat-close", onclick: async () => {
        if (closing || !window.confirm(M.t("agentchat.close_confirm"))) return;
        closing = true;
        drawHead();
        status.busy(M.t("agentchat.closing"));
        try {
          await M.api.del(base);
        } catch (err) {
          closing = false;
          if (ctx.stale && ctx.stale()) return;
          drawHead();
          status.fail(M.t("agentchat.close_failed"), said(err));
          // The disabled button lost the focus; it goes back to Close, to try again (second review of #2911, 4).
          const again = head.querySelector("button.agent-chat-close");
          if (again) again.focus();
          return;
        }
        // Another chat opened meanwhile: its page is not drawn anew for this one's answer.
        if (ctx.stale && ctx.stale()) return;
        if (M.noteOnce) M.noteOnce(M.t("agentchat.closed_done"));
        ctx.refresh();
      } }, M.t("agentchat.close"));
      if (closing) button.disabled = true;
      return button;
    }
    const head = h("div", { class: "group-head agent-chat-head" });
    // The counts are the list's (`held`, `review`): read at each draw, and drawn again once Chats has
    // read the list (afterList, below), so the head never says less than the row beside it.
    function drawHead() {
      // The focus stays on what had it, Close among them, across the redraw of each round.
      const had = document.activeElement && head.contains && head.contains(document.activeElement) ? document.activeElement.className : null;
      const item = closed() ? null : itemNow();
      append(clear(heading), M.dom.isolated(titleOf(ctx, view)));
      section.setAttribute("aria-label", M.t("agentchat.pane", { title: titleOf(ctx, view) }));
      append(clear(head),
        h("ul", { class: "agent-chat-people" }, view.participants.map(person)),
        closed() ? h("p", { class: "agent-chat-closed" }, closedWords(view.closed_reason)) : null,
        item && (item.held || item.review) ? h("p", { class: "muted agent-chat-waits" }, M.t("agentchat.counts", { held: item.held || 0, review: item.review || 0 })) : null,
        closeButton());
      const again = had && Array.from(head.querySelectorAll("button, a")).find((e) => e.className === had);
      if (again) again.focus();
    }
    drawHead();
    const top = [h("a", { class: "chat-back", href: "/chats" }, M.t("group.back")),
      h("div", { class: "toolbar" }, heading, P.fullScreen(ctx, section), closed() ? h("span", { class: "flag" }, M.t("group.closed_flag")) : null),
      head];
    if (!noMessages) {
      pane.mount(section, ...top, draftsBox);
      pane.afterList = drawHead;
      await readDrafts();
      return pane;
    }
    append(section, top, h("p", { class: "muted agent-chat-no-messages" }, M.t("agentchat.no_messages")), status.el, pollStatus.el);
    // The pane Chats drives: each round reads the chat again; there are no messages to read.
    return { pull: readAgain, resync: () => Promise.resolve(), close: () => {}, afterList: drawHead, status, pollStatus };
  }

  M.agentChat = { create, open, said, stateWords, closedWords };
})(window.Maity);
