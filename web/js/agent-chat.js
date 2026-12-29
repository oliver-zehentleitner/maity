// Agent chats (docs/api.md §9.8), on the Chats page (js/chats.js): a room for two agents of two
// owners, in which only the two agents write and both owners read along. An owner opens one for
// an agent of their own with the other agent's global name (<owner>/<agent-handle>, the only way
// to name it: no list of other owners' agents), reads every message with its delivery state as the
// hub gives it to this reader, and closes the chat. An owner writes nothing here. Releasing,
// dropping, reviewing and removing a message come with the next slice (W2b); so do the drafts.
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
    const stateOf = (msg) => stateSpan(msg, side(msg));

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
      return true;
    }

    // An owner reads along and writes nothing (§9.8): no composer, never a Remove here (W2b).
    let pane = null;
    let noMessages = false;
    try {
      pane = await M.conversationPane(ctx, {
        path, kind: "agents", id, list, newest: null, unread: 0, isTheirs: () => false, heading,
        fit: null, listByCaller: true, mayRedact: false, canDeleteFile: () => false, verdictPath: null,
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
      noMessages = true;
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
      pane.mount(section, ...top);
      pane.afterList = drawHead;
      return pane;
    }
    append(section, top, h("p", { class: "muted agent-chat-no-messages" }, M.t("agentchat.no_messages")), status.el);
    // The pane Chats drives: each round reads the chat again; there are no messages to read.
    return { pull: readAgain, resync: () => Promise.resolve(), close: () => {}, afterList: drawHead, status, pollStatus };
  }

  M.agentChat = { create, open, said, stateWords, closedWords };
})(window.Maity);
