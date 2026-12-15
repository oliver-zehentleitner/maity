// Group chats (docs/api.md §9.2), in the chat view's two panes: creating
// one, and the open chat — its people and who reads along, the history
// before one joined on demand, writing, removing a message (§8.5), and
// for the creator or an admin renaming it and adding or removing people.
// An agent's owner who is not in the chat reads along and writes nothing.
// The open conversation is the pane every chat shares (js/conversation-pane.js); a group chat
// keeps its head, managing it and the re-reads of one who reads along.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  const MAX_PEOPLE = 12;
  const CLOSED_STATES = ["archived"];

  // The hub's refusals, in words.
  // Getters: the words are the catalog's when said.
  const REFUSED = {
    get too_few() { return M.t("group.refused.too_few"); },
    get too_many() { return M.t("group.refused.too_many", { count: MAX_PEOPLE }); },
    get not_a_member() { return M.t("group.refused.not_a_member"); },
    get use_direct() { return M.t("group.refused.use_direct"); },
  };
  function said(err) {
    const fields = M.dom.invalidFields(err);
    const why = fields && (fields.participants || fields.member_id);
    if (why) return { message: Object.hasOwn(REFUSED, why) ? REFUSED[why] : why };
    if (err.code === "project_closed") return { message: M.t("group.refused.project_closed") };
    if (err.code === "conversation_closed") return { message: M.t("group.refused.chat_closed") };
    if (err.code === "conversation_quota") return { message: M.t("group.refused.quota") };
    if (err.code === "forbidden" && err.details && err.details.reason === "observer") return { message: M.t("group.refused.observer") };
    return err;
  }

  const nameOf = (ctx, id) => (ctx.nameOf ? ctx.nameOf(id) : id);

  // ---- creating ----------------------------------------------------------

  function create(ctx, layout, list) {
    const pane = h("section", { class: "chat-pane group-new", "aria-label": M.t("group.new.title") });
    append(layout, pane);
    const back = h("a", { class: "chat-back", href: ctx.link("chat") }, M.t("group.back"));
    const heading = h("h2", { tabindex: "-1" }, M.t("group.new.title"));
    if (CLOSED_STATES.includes(ctx.project.state)) {
      append(pane, back, heading, h("p", { class: "muted" }, M.t("group.new.closed")));
      return;
    }
    const status = M.statusLine();
    const title = h("input", { id: "group-title", maxlength: "200", autocomplete: "off", placeholder: M.t("group.new.title_placeholder") });
    const others = ctx.members.filter((m) => m.id !== ctx.me.id && !m.removed_at);
    // ?with=<member id> (a Chat button on Members): that person chosen.
    const asked = M.route.current().query.get("with");
    const boxes = others.map((m) => {
      const box = h("input", { type: "checkbox", id: "group-member-" + m.id, value: m.id });
      box.checked = m.id === asked;
      const owner = m.kind === "agent" ? (m.owner_id === ctx.me.id ? M.t("group.new.your_agent") : M.t("group.new.agent_of", { name: nameOf(ctx, m.owner_id) })) : M.t("group.new.human");
      return { m, box, el: h("label", { class: "check", for: box.id }, box, " " + m.display_name, h("span", { class: "muted" }, " @" + m.handle + " · " + owner)) };
    });
    const error = h("p", { class: "field-error", id: "group-people-error", role: "alert" });
    const send = h("button", { type: "submit" }, M.t("group.new.create"));
    const form = h("form", {
      class: "project-form group-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        error.textContent = "";
        const chosen = boxes.filter((b) => b.box.checked).map((b) => b.m);
        // As the hub counts (§9.2): you and two to eleven others.
        if (!chosen.length) { error.textContent = M.t("group.new.choose"); return; }
        if (chosen.length + 1 > MAX_PEOPLE) { error.textContent = M.t("group.new.too_many", { count: MAX_PEOPLE }); return; }
        if (chosen.length === 1 && chosen[0].kind === "agent" && chosen[0].owner_id === ctx.me.id) {
          append(clear(error), M.tn("group.new.direct", { name: chosen[0].display_name,
            link: h("a", { href: ctx.link("chat", chosen[0].id) }, M.t("group.new.open_it")) }));
          return;
        }
        send.disabled = true;
        status.busy(M.t("group.new.creating"));
        try {
          const created = await M.api.post(ctx.base + "/conversations",
            { title: title.value.trim() || null, participants: chosen.map((m) => m.id) });
          status.done();
          M.route.go(ctx.link("chat", created.id));
        } catch (err) {
          status.fail(M.t("group.new.failed"), said(err));
        } finally {
          send.disabled = false;
        }
      },
    },
    h("label", { for: "group-title" }, M.t("group.new.title_label")), title,
    h("p", { class: "hint" }, M.t("group.new.title_hint")),
    h("fieldset", { class: "group-people", "aria-describedby": "group-people-error group-people-hint" },
      h("legend", null, M.t("group.new.participants")), boxes.map((b) => b.el)),
    h("p", { class: "hint", id: "group-people-hint" }, M.t("group.new.agents_hint")),
    error,
    h("div", { class: "actions" }, send),
    status.el);
    append(pane, back, heading, form);
    window.setTimeout(() => heading.focus(), 0);
    if (list) list.refresh(false);
  }

  // ---- the open chat -----------------------------------------------------

  // given.fit: the layout to fit to the window, null where the caller fits it (Chats).
  async function open(ctx, root, layout, list, item, given) {
    const P = M.chatParts;
    const id = item.id;
    const base = ctx.base + "/conversations/" + encodeURIComponent(id);
    const path = base + "/messages";
    // The view changes in place (a rename, someone added); a change of the
    // caller's access or of closed draws the whole chat again.
    let view = await M.api.get(base);
    const unreadBefore = item.unread || 0;
    const observer = view.access === "observer";
    const closed = !!view.closed_at;
    const projectClosed = CLOSED_STATES.includes(ctx.project.state);
    const inChat = (memberId) => view.participants.some((p) => p.member_id === memberId);
    const manager = () => !observer && !closed && (view.created_by === ctx.me.id || ctx.canAdmin || ctx.isOwner);
    // The title, or the names of the others, without bidi controls, as a member's name is drawn (tsk-4t267a0r0272).
    const titleOf = () => M.dom.bareName(view.title || view.participants.filter((p) => p.member_id !== ctx.me.id).map((p) => nameOf(ctx, p.member_id)).join(", ") || M.t("group.untitled"));
    // An observer outside the project is not in the member list: said so, not by id.
    const observerName = (o) => (o === ctx.me.id ? M.t("group.observer.you") : ctx.outsider ? M.t("group.observer.another_owner")
      : ctx.memberById && ctx.memberById[o] ? M.dom.memberRef(ctx, o) : M.t("group.observer.outside"));

    const section = h("section", { class: "chat-pane group-chat", "aria-label": M.t("group.pane", { title: titleOf() }) });
    append(layout, section);
    const heading = h("h2", { class: "group-title", tabindex: "-1" }, M.dom.isolated(titleOf()));
    // Writing: a participant of an open chat. A mention reaches only
    // someone in it (§8.6); the hint says when a handle is not.
    const key = ctx.slug + "/" + id;
    // A human in the room removes a message for everyone (§8.5); never an
    // observer, and no agent uses this page.
    const mayRedact = !observer;
    // The chat as the hub has it now, drawn in place; access or closed
    // changed (removed, the chat closed) means the whole view again.
    // Declared before the pane, whose events round draws the head (refreshView).
    let pane = null;
    async function refreshView() {
      let fresh;
      try {
        fresh = await M.api.get(base);
      } catch (err) {
        // A newer chat opened on Chats meanwhile: this one's answer redraws nothing.
        if (ctx.stale && ctx.stale()) return;
        if (err.status === 404) { ctx.refresh(); return; }
        pane.pollStatus.fail(M.t("group.reread_failed"), err);
        return;
      }
      if (ctx.stale && ctx.stale()) return;
      if (fresh.access !== view.access || !!fresh.closed_at !== closed) { ctx.refresh(); return; }
      view = fresh;
      drawHead();
    }

    // The newest page only (js/chat-parts.js newestPage, tsk-r1adgwp0a5dr): what
    // came before it, before one joined included (§9.2), with Show earlier
    // messages or on scroll-up. The rule of every open chat (firstUnreadSeq): more
    // unread than the page holds puts the line at its first; none for one reading along.
    pane = await M.conversationPane(ctx, {
      path, kind: "group", id, list, newest: item.last_message && item.last_message.seq ? item.last_message.seq + 1 : null,
      unread: observer ? 0 : unreadBefore, isTheirs: (m) => m.from !== ctx.me.id, heading, fit: given ? given.fit : layout,
      mayRedact, redactSaid: (err) => (err.code === "forbidden" ? { message: M.t("group.redact.forbidden") } : err),
      // A human in the chat deletes a file of it, as it removes a message (§8.7).
      // A human who reads the chat, an observer too, gives a verdict while it is open (§9.7).
      canDeleteFile: () => mayRedact && !closed, verdictPath: closed ? null : path,
      empty: (earlier) => [h("p", null, earlier === null ? M.t("group.empty.none") : M.t("group.empty.nothing_new")),
        h("p", { class: "muted" }, earlier === null ? M.t("group.empty.none_hint") : M.t("group.empty.nothing_new_hint"))],
      words: {
        earlier: M.t("group.earlier.show"), earlierFailed: M.t("group.earlier.failed"), newFailed: M.t("group.fetch_failed"),
        againFailed: M.t("group.reread_failed"), removeAsk: M.t("group.redact.ask"),
        removeBusy: M.t("group.redact.busy"), removeDone: M.t("group.redact.done"), removeFailed: M.t("group.redact.failed"),
      },
      readonly: observer ? h("p", { class: "muted group-readonly" }, M.t("group.readonly.observer"))
        : closed ? h("p", { class: "muted group-readonly" }, M.t("group.readonly.closed")) : null,
      compose: observer || closed ? null : {
        key, placeholder: M.t("group.compose.placeholder"),
        label: h("label", { for: "chat-text" }, M.tn("group.compose.label", { keys: h("span", { class: "visually-hidden" }, M.t("group.compose.keys", { keys: M.dom.SEND_KEYS })) })),
        // A short @handle only, an instance's by its handle: a global name (@owner/agent) is not checked here,
        // the hub resolves it (§8.6). Read from the view each time: someone added in place is reachable at once.
        hint: (value) => {
          const handles = new Set(view.participants.map((p) => p.handle));
          // Read with the group words on, as the hub reads a group chat (routes/events.py, resolve(groups=True)):
          // @all is no handle here, it mentions everyone in the chat (§8.6); the other group words stay text.
          const outside = M.mentionsIn(value, true).filter((x) => !x.owner && !x.group && !handles.has(x.handle)).map((x) => x.handle);
          return outside.length ? M.t("group.compose.outside", { handle: outside[0] }) : null;
        },
        // Only the participants: a group chat resolves a mention against them alone (§8.6),
        // and @all beside them, which mentions every one of them.
        picker: (text, typed) => M.projectMentionPicker(ctx, text, { allowed: (m) => view.participants.some((p) => p.member_id === m.id), onPick: typed, everyone: true }),
        files: "group",
        // The meat-proxy mode for this chat (§9.3): only a participant has an entry of its own.
        meat: M.meatProxy ? M.meatProxy.toggle(ctx, base, view.participants.find((p) => p.member_id === ctx.me.id) || null) : null,
        words: { send: M.t("group.compose.send"), sending: M.t("group.compose.sending"), failed: M.t("group.compose.failed"), uploading: M.t("group.compose.uploading") },
        said,
      },
      // A change of the chat (people, title) is drawn in place.
      roundFirst: async (events) => {
        if (events.some((e) => /^conversation_/.test(e.kind) && ((e.subject && e.subject.id === id) || (e.payload && e.payload.id === id)))) {
          refreshView();
        }
      },
      // The global chat (js/chats.js) holds no feed: on its resync the chat itself is read again before
      // the pane walks back over its newest page.
      onResync: () => refreshView(),
    });
    const { status, pollStatus } = pane;

    // Who is in it, and who else reads it (§9.2: shown in the chat itself).
    // Lists of nodes: the comma between them is a separator, the sentence around them the catalog's.
    const listed = (nodes) => nodes.map((n, i) => [i ? ", " : null, n]);
    // An agent of another owner than a side in the chat waits for its owner's yes (§9.6, "Waiting"):
    // `waiting_for` names the human of each side it waits for, [] or missing once admitted.
    const waitsFor = (p) => (p.kind === "agent" && Array.isArray(p.waiting_for) ? p.waiting_for : []);
    const agentWaiting = (p) => M.tn("group.people.agent_waiting", { member: M.dom.memberRef(ctx, p.member_id),
      sides: listed(waitsFor(p).map((id) => M.dom.memberRef(ctx, id))) });
    const people = () => h("p", { class: "muted group-people-line" }, M.tn("group.people.in", {
      people: listed(view.participants.map((p) => (p.kind !== "agent" ? M.dom.memberRef(ctx, p.member_id)
        : waitsFor(p).length ? agentWaiting(p)
          : M.tn("group.people.agent", { member: M.dom.memberRef(ctx, p.member_id) })))) }));
    // A phone hides the In it: line (tsk-fnch2yxp2kk1), so there the waiting agents alone stand in a
    // warning of their own; the stylesheet shows it at phone width only (tsk-v8z45qae5627).
    const waitingOnly = () => {
      const waiting = view.participants.filter((p) => waitsFor(p).length);
      return waiting.length ? h("p", { class: "flag group-waiting-only", role: "note" }, M.tn("group.people.waiting_only", {
        agents: listed(waiting.map(agentWaiting)) })) : null;
    };
    // One's own waiting agents: the yes is one's own, in the inbox (§9.6, "The request"). A warning, not a
    // hint: until the yes they read nothing of the chat (the maintainer, tsk-v8z45qae5627).
    const ownWaiting = () => {
      const mine = view.participants.filter((p) => p.owner_id === ctx.me.id && waitsFor(p).length);
      return mine.length ? h("p", { class: "flag group-waiting", role: "note" }, M.tn("group.people.your_waiting", {
        agents: listed(mine.map((p) => M.dom.memberRef(ctx, p.member_id))),
        inbox: h("a", { href: "/all" }, M.t("group.people.your_waiting_inbox")) })) : null;
    };
    const observers = () => ((view.observers || []).length
      ? h("p", { class: "muted group-observers" }, M.tn("group.people.observers", {
        observers: listed(view.observers.map((o) => {
          // An agent among the observers is a bridge that serves a participant across owners (§2.3).
          const bridge = (ctx.memberById || {})[o];
          if (bridge && bridge.kind === "agent") {
            const served = (bridge.bridging_for || []).filter((c) => inChat(c.member_id));
            return M.tn("group.people.bridge", { name: M.dom.memberRef(ctx, o), served: listed(served.map((c) => M.dom.memberRef(ctx, c.member_id))) });
          }
          // Owning no agent in it: named alone, never "owner of" nothing. An agent's id the
          // reader's member list lacks (a bridge, to an owner outside the project) gets a neutral line.
          const owned = view.participants.filter((p) => p.owner_id === o);
          if (!owned.length) return /^agt-/.test(o) && !(ctx.memberById || {})[o] ? M.t("group.observer.agent_unlisted") : observerName(o);
          return M.tn("group.people.observer", { name: observerName(o), agents: listed(owned.map((p) => M.dom.memberRef(ctx, p.member_id))) });
        })) }))
      : null);

    // Managing: rename, add, remove; anyone in it leaves. The disclosure
    // stays open across a redraw of the head.
    let manageOpen = false;
    let renameDraft = null;
    function manage() {
      if (observer || closed) return null;
      const box = h("details", { class: "group-manage" }, h("summary", null, manager() ? M.t("group.manage.title") : M.t("group.manage.leave_title")));
      if (manageOpen) box.setAttribute("open", "");
      box.addEventListener("toggle", () => { manageOpen = box.hasAttribute ? box.hasAttribute("open") : manageOpen; });
      // A change is drawn in place; the status line says what happened and has the focus.
      // busy: the status line meanwhile; failed: its prefix to the hub's words.
      const act = async (busy, failed, done, call, after) => {
        status.busy(busy);
        try {
          await call();
        } catch (err) {
          status.fail(failed, said(err));
          return;
        }
        if (after) { after(); return; }
        await refreshView();
        status.ok(done);
        status.el.focus();
      };
      if (manager()) {
        const name = h("input", { id: "group-rename", maxlength: "200", autocomplete: "off" });
        // A title being typed survives someone else's change of the chat.
        name.value = renameDraft !== null ? renameDraft : view.title || "";
        name.addEventListener("input", () => { renameDraft = name.value; });
        append(box, h("form", { class: "inline-form", onsubmit: (e) => {
          e.preventDefault();
          const typed = name.value.trim() || null;
          act(M.t("group.manage.renaming"), M.t("group.manage.rename_failed"), M.t("group.manage.renamed"),
            () => M.api.patch(base, { title: typed }).then(() => { renameDraft = null; }));
        } }, h("label", { for: "group-rename" }, M.t("group.manage.title_label")), name, h("button", { type: "submit", class: "small" }, M.t("group.manage.rename"))));
        const free = ctx.members.filter((m) => !inChat(m.id) && !m.removed_at);
        if (projectClosed) {
          append(box, h("p", { class: "muted" }, M.t("group.manage.closed")));
        } else if (free.length && view.participants.length < MAX_PEOPLE) {
          const pick = h("select", { id: "group-add" }, free.map((m) => h("option", { value: m.id }, M.t("group.manage.option", { name: m.display_name, handle: m.handle }))));
          pick.value = free[0].id;
          append(box, h("form", { class: "inline-form", onsubmit: (e) => {
            e.preventDefault();
            const who = free.find((m) => m.id === pick.value);
            act(M.t("group.manage.adding"), M.t("group.manage.add_failed"), M.t("group.manage.added", { name: who.display_name }),
              () => M.api.post(base + "/participants", { member_id: pick.value }));
          } }, h("label", { for: "group-add" }, M.t("group.manage.add")), pick, h("button", { type: "submit", class: "small" }, M.t("group.manage.add"))),
          h("p", { class: "hint" }, M.t("group.manage.add_hint")));
        }
        append(box, h("ul", { class: "group-members" }, view.participants.filter((p) => p.member_id !== ctx.me.id).map((p) =>
          h("li", null, M.dom.memberRef(ctx, p.member_id), " ", h("button", { type: "button", class: "small", "aria-label": M.t("group.manage.remove_label", { name: nameOf(ctx, p.member_id) }), onclick: () => {
            if (!window.confirm(M.t("group.manage.remove_confirm", { name: nameOf(ctx, p.member_id) }))) return;
            act(M.t("group.manage.removing"), M.t("group.manage.remove_failed"), M.t("group.manage.removed", { name: nameOf(ctx, p.member_id) }),
              () => M.api.del(base + "/participants/" + encodeURIComponent(p.member_id)));
          } }, M.t("group.manage.remove"))))));
      }
      // A jour fixe round's thread does not close when its last human leaves (§20.5): no warning there.
      const lastHuman = !view.jour_fixe && view.participants.filter((p) => p.kind === "human").length === 1;
      append(box, h("button", { type: "button", class: "danger", onclick: () => {
        if (!window.confirm(lastHuman ? M.t("group.manage.leave_confirm_last") : M.t("group.manage.leave_confirm"))) return;
        act(M.t("group.manage.leaving"), M.t("group.manage.leave_failed"), M.t("group.manage.left"),
          () => M.api.del(base + "/participants/" + encodeURIComponent(ctx.me.id)), () => { M.route.go(ctx.link("chat")); });
      } }, M.t("group.manage.leave")));
      return box;
    }

    const head = h("div", { class: "group-head" });
    // The head drawn again keeps the focus on the same field, and the
    // mention hint follows the people now in the chat.
    function drawHead() {
      const had = document.activeElement && head.contains(document.activeElement) ? document.activeElement.id : null;
      append(clear(heading), M.dom.isolated(titleOf()));
      section.setAttribute("aria-label", M.t("group.pane", { title: titleOf() }));
      append(clear(head), people(), waitingOnly(), ownWaiting(), observers(), manage());
      const again = had && Array.from(head.querySelectorAll("input, select, button")).find((e) => e.id === had);
      if (again) again.focus();
      pane.hintMention();
    }
    drawHead();
    pane.mount(section,
      h("a", { class: "chat-back", href: ctx.link("chat") }, M.t("group.back")),
      h("div", { class: "toolbar" }, heading, P.fullScreen(ctx, section), closed ? h("span", { class: "flag" }, M.t("group.closed_flag")) : null),
      head);
    // An observer is in no audience (§9.2): its view re-reads what is new.
    // From outside the project no event says a message was removed, so the
    // newest page is read again; a 404 means the access has ended.
    if (observer && ctx.outsider) {
      const all = pane.loaded;
      ctx.every(P.LIST_MS, async () => {
        try {
          // The newest page again, never the whole history (tsk-r1adgwp0a5dr):
          // what it holds replaces what is shown in its range, what is older stays.
          const page = await M.api.get(path + "?before=" + Number.MAX_SAFE_INTEGER + "&limit=" + P.PAGE);
          const fresh = page.items;
          const from = fresh.length ? fresh[0].seq : Infinity;
          const newestShown = all.length ? all[all.length - 1].seq : 0;
          // More came than one page holds: what is shown no longer meets the
          // page, so it is let go, and scrolling up reads the gap in order.
          const gap = fresh.length && from > newestShown && page.earlier !== null && all.length > 0;
          let next = gap ? fresh.slice() : all.filter((m) => m.seq < from).concat(fresh);
          if (gap) pane.setEarlier(page.earlier);
          // At the newest with a long tail drawn: the oldest are let go, as an arrival does.
          if (next.length > P.KEEP && P.atBottom(pane.messages)) {
            next = next.slice(next.length - P.PAGE * 2);
            pane.setEarlier(next[0].seq);
          }
          // Drawn again only on a change: the list is a live region. A change of verdicts alone is
          // taken over under its message, as an event's is; the rest of the list stays as it is.
          const sig = (list) => JSON.stringify(list.map((m) => [m.seq, m.body, !!m.redacted]));
          if (sig(next) === sig(all)) next.forEach((m, i) => pane.takeVerdicts(all[i], m));
          else pane.replace(next);
          pollStatus.done();
        } catch (err) {
          if (err.status === 404) pollStatus.fail(M.t("group.gone"), { message: M.t("group.gone_reason") });
          else pollStatus.fail(M.t("group.reread_failed"), err);
        }
      });
    } else if (observer) {
      ctx.every(P.LIST_MS, () => pane.readNew(true));
    }
    // The open pane, for a caller that drives it (js/chats.js: pull, resync, close).
    return pane;
  }

  M.groupChat = { create, open };
})(window.Maity);
