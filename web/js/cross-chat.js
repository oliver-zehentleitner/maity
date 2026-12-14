// Cross-project group chats (docs/api.md §9.5), on the Chats page
// (js/chats.js): a room the owner holds for agent profiles they own,
// including agents that share no project. No attachments, no meat-proxy
// switch and no per-participant wake: a mention is the only wake, and
// reporting a message here is not built (§16.8). The open conversation is
// the pane every chat shares (js/conversation-pane.js), as a group chat's
// messages; a cross chat keeps its head, managing it, leaving, and the
// re-read of the chat itself on each round of the Chats page.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  const MAX_PEOPLE = 12;

  const REFUSED = {
    get too_few() { return M.t("cross.refused.too_few"); },
    get too_many() { return M.t("cross.refused.too_many", { count: MAX_PEOPLE }); },
    get agents_only() { return M.t("cross.refused.agents_only"); },
    get deleted() { return M.t("cross.refused.deleted"); },
    get no_membership() { return M.t("cross.refused.no_membership"); },
    get use_group() { return M.t("cross.refused.use_group"); },
    get not_in_cross_chat() { return M.t("cross.compose.no_files"); },
  };
  // `naming`: the call names agents (creating the chat, adding one), so a 404 is about an
  // agent the caller does not own; on every other call it is the chat (or the message) gone.
  function said(err, naming) {
    const fields = M.dom.invalidFields(err);
    const why = fields && (fields.participants || fields.member_id || fields.attachments);
    if (why && Object.hasOwn(REFUSED, why)) return { message: REFUSED[why] };
    if (err.code === "conversation_closed") return { message: M.t("cross.refused.closed") };
    if (err.code === "conversation_quota") return { message: M.t("cross.refused.quota") };
    if (err.status === 404) return { message: naming ? M.t("cross.refused.not_found") : M.t("cross.missing") };
    if (err.details && err.details.reason === "already_redacted") return { message: M.t("cross.refused.already") };
    return err;
  }

  // The title, or the names of the others, without bidi controls, as a member's name is drawn (tsk-4t267a0r0272).
  const titleOf = (ctx, view) => M.dom.bareName(view.title || M.fmt.list(view.participants.filter((p) => p.member_id !== ctx.me.id).map((p) => ctx.nameOf(p.member_id))) || M.t("cross.untitled"));

  // One's own agent profiles (§6.3). A profile with no membership cannot be added.
  async function profiles(ctx) {
    const list = await M.api.getAll("/agents");
    return list.items.filter((a) => a.owner_id === ctx.me.id && !a.deleted_at);
  }

  function indexMembers(ctx, view) {
    const map = {};
    Object.values(ctx.pctxs || {}).forEach((p) => {
      Object.keys(p.memberById || {}).forEach((id) => { map[id] = p.memberById[id]; });
    });
    (view ? view.participants : []).forEach((p) => {
      if (map[p.member_id]) return;
      const named = ctx.agentNames && ctx.agentNames[p.member_id];
      map[p.member_id] = { id: p.member_id, kind: p.kind, handle: p.handle, display_name: named || p.handle || p.member_id, presence: "offline" };
    });
    return map;
  }

  // The projects the hub put on an agent participant, as marks.
  function projectMarks(ctx, fullNames) {
    if (!fullNames || !fullNames.length) return null;
    return h("span", { class: "msg-projects" }, fullNames.map((full, i) => {
      const known = (ctx.projects || []).find((p) => p.full_name === full);
      const name = (known && known.name) || full;
      return h("span", { class: "msg-project", title: name },
        M.projectMark(full, name, (ctx.projectViews || {})[full], "small"),
        h("span", { class: "visually-hidden" }, (i ? ", " : "") + name));
    }));
  }

  // ---- creating ----------------------------------------------------------

  async function create(ctx, holder) {
    const pane = h("section", { class: "chat-pane cross-new", "aria-label": M.t("cross.new.title") });
    append(holder, pane);
    const back = h("a", { class: "chat-back", href: "/chats" }, M.t("group.back"));
    const heading = h("h2", { tabindex: "-1" }, M.t("cross.new.title"));
    const status = M.statusLine();
    let agents = [];
    try {
      agents = await profiles(ctx);
    } catch (err) {
      append(pane, back, heading, h("p", { class: "send-status failed" }, M.t("agents.project.read_failed", { reason: err.message })));
      return;
    }
    if (ctx.stale && ctx.stale()) return;
    const usable = agents.filter((a) => (a.memberships || []).length);
    if (usable.length < 2) {
      append(pane, back, heading, h("p", { class: "muted" }, M.t("cross.new.none")));
      window.setTimeout(() => heading.focus(), 0);
      return;
    }
    const title = h("input", { id: "cross-title", maxlength: "200", autocomplete: "off", placeholder: M.t("group.new.title_placeholder") });
    const boxes = agents.map((a) => {
      const box = h("input", { type: "checkbox", id: "cross-member-" + a.id, value: a.id });
      const where = (a.memberships || []).map((m) => m.project).join(", ");
      const note = where ? where : M.t("cross.new.no_project");
      if (!where) box.disabled = true;
      return { a, box, el: h("label", { class: "check", for: box.id }, box, " " + a.display_name, h("span", { class: "muted" }, " @" + a.handle + " · " + note)) };
    });
    const error = h("p", { class: "field-error", role: "alert" });
    const send = h("button", { type: "submit" }, M.t("group.new.create"));
    const form = h("form", {
      class: "project-form group-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        error.textContent = "";
        const chosen = boxes.filter((b) => b.box.checked).map((b) => b.a);
        if (chosen.length < 2) { error.textContent = M.t("cross.refused.too_few"); return; }
        if (chosen.length + 1 > MAX_PEOPLE) { error.textContent = M.t("cross.refused.too_many", { count: MAX_PEOPLE }); return; }
        send.disabled = true;
        status.busy(M.t("group.new.creating"));
        try {
          const created = await M.api.post("/me/cross-chats", { title: title.value.trim() || null, participants: chosen.map((a) => a.id) });
          status.done();
          M.route.go("/chats/cross/" + encodeURIComponent(created.id));
        } catch (err) {
          status.fail(M.t("cross.new.failed"), said(err, true));
        } finally {
          send.disabled = false;
        }
      },
    },
    h("label", { for: "cross-title" }, M.t("group.new.title_label")), title,
    h("p", { class: "hint" }, M.t("cross.new.title_hint")),
    h("fieldset", { class: "group-people" },
      h("legend", null, M.t("group.new.participants")), boxes.map((b) => b.el)),
    h("p", { class: "hint" }, M.t("cross.new.hint")),
    error,
    h("div", { class: "actions" }, send),
    status.el);
    append(pane, back, heading, form);
    window.setTimeout(() => heading.focus(), 0);
  }

  // ---- the open chat -----------------------------------------------------

  async function open(ctx, holder, list, id) {
    const P = M.chatParts;
    const base = "/me/cross-chats/" + encodeURIComponent(id);
    const path = base + "/messages";
    let view;
    try {
      view = await M.api.get(base);
    } catch (err) {
      if (err.status === 404) {
        append(holder, h("p", { class: "error", role: "alert" }, M.t("cross.missing")));
        return;
      }
      throw err;
    }
    if (ctx.stale && ctx.stale()) return;
    ctx.memberById = indexMembers(ctx, view);
    ctx.nameOf = (who) => {
      const member = ctx.memberById[who];
      return (member && member.display_name) || who;
    };
    // An agent's projects are the ones the hub put on the participant (§9.5).
    ctx.projectsOf = (memberId) => {
      const person = view.participants.find((p) => p.member_id === memberId);
      if (!person || person.kind !== "agent") return [];
      return (person.projects || []).map((full) => {
        const known = (ctx.projects || []).find((p) => p.full_name === full);
        return { slug: full, name: (known && known.name) || full, view: (ctx.projectViews || {})[full] };
      });
    };
    const item = list.crossItem ? list.crossItem(id) : null;
    const unreadBefore = item && item.unread || 0;
    const closed = () => !!view.closed_at;
    const owner = () => view.created_by === ctx.me.id;
    const inChat = (memberId) => view.participants.some((p) => p.member_id === memberId);

    const section = h("section", { class: "chat-pane cross-chat", "aria-label": M.t("cross.pane", { title: titleOf(ctx, view) }) });
    append(holder, section);
    const heading = h("h2", { class: "group-title", tabindex: "-1" }, M.dom.isolated(titleOf(ctx, view)));
    const offered = () => view.participants.map((p) => {
      const member = ctx.memberById[p.member_id] || {};
      return Object.assign({}, member, { id: p.member_id, kind: p.kind, handle: p.handle, display_name: member.display_name || p.handle });
    });

    // The shared pane with a cross chat's rules: no file, no verdict (§9.7), the owner removes a
    // message (also once it is closed) by its id on the chat's own route, the draft under
    // "cross/<id>", a closed chat read only. The rule of every open chat (firstUnreadSeq): more
    // unread than the page holds puts the line at its first.
    let pane = null;
    pane = await M.conversationPane(ctx, {
      path, kind: "cross", id, list, newest: item && item.last_message && item.last_message.seq ? item.last_message.seq + 1 : null,
      unread: unreadBefore, isTheirs: (m) => m.from !== ctx.me.id, heading,
      // Only ever on Chats, which fits its own layout and reads the list after each round (js/chats.js update).
      fit: null, listByCaller: true,
      mayRedact: owner(), redactSaid: (err) => said(err),
      redactPath: (msg) => base + "/messages/" + encodeURIComponent(msg.id) + "/redact",
      canDeleteFile: () => false, verdictPath: null,
      empty: (earlier) => [h("p", null, earlier === null ? M.t("group.empty.none") : M.t("group.empty.nothing_new")),
        h("p", { class: "muted" }, earlier === null ? M.t("group.empty.none_hint") : M.t("group.empty.nothing_new_hint"))],
      words: {
        earlier: M.t("group.earlier.show"), earlierFailed: M.t("group.earlier.failed"), newFailed: M.t("group.fetch_failed"),
        againFailed: M.t("group.fetch_failed"), removeAsk: M.t("group.redact.ask"),
        removeBusy: M.t("group.redact.busy"), removeDone: M.t("group.redact.done"), removeFailed: M.t("group.redact.failed"),
      },
      readonly: closed() ? h("p", { class: "muted group-readonly" }, M.t("cross.readonly.closed")) : null,
      compose: closed() ? null : {
        key: "cross/" + id, placeholder: M.t("group.compose.placeholder"),
        label: h("label", { for: "chat-text" }, M.tn("group.compose.label", { keys: h("span", { class: "visually-hidden" }, M.t("group.compose.keys", { keys: M.dom.SEND_KEYS })) })),
        // A short @handle only: a global name (@owner/agent) is not checked here, the hub resolves it. The group
        // words are off, as the hub reads a cross chat (cross_chats.py, candidates): @all stays text, no hint.
        hint: (value) => {
          const handles = new Set(view.participants.map((p) => p.handle));
          const outside = M.mentionsIn(value).filter((x) => !x.owner && !handles.has(x.handle)).map((x) => x.handle);
          return outside.length ? M.t("group.compose.outside", { handle: outside[0] }) : null;
        },
        picker: (text, typed) => M.mentionPicker(text, () => Promise.resolve(offered()), ctx.me.id, { allowed: (m) => inChat(m.id), onPick: typed }),
        files: null,
        words: { send: M.t("group.compose.send"), sending: M.t("group.compose.sending"), failed: M.t("group.compose.failed") },
        said: (err) => said(err),
      },
      // A cross chat has no feed (§9.5): Chats drives the pane, which walks back over what is shown
      // for a removal made elsewhere (another session of the owner) and reads what is new. Before
      // what is new, the chat itself is read again: its people and title drawn in place, a change of
      // access or of closed draws the page anew.
      onPull: async () => {
        let again;
        try {
          again = await M.api.get(base);
        } catch (err) {
          // A newer chat opened meanwhile: this one's answer redraws nothing.
          if (ctx.stale && ctx.stale()) return false;
          if (err.status === 404) pane.pollStatus.fail(M.t("group.gone"), { message: M.t("cross.missing") });
          else pane.pollStatus.fail(M.t("group.fetch_failed"), err);
          return false;
        }
        if (ctx.stale && ctx.stale()) return false;
        if (again.access !== view.access || !!again.closed_at !== closed()) { ctx.refresh(); return false; }
        view = again;
        ctx.memberById = indexMembers(ctx, view);
        drawHead();
        return true;
      },
      gone: (err) => {
        if (err.status !== 404) return false;
        pane.pollStatus.fail(M.t("group.gone"), { message: M.t("cross.missing") });
        return true;
      },
    });
    if (ctx.stale && ctx.stale()) return;
    const { status, pollStatus } = pane;

    const listed = (nodes) => nodes.map((n, i) => [i ? ", " : null, n]);
    const people = () => h("p", { class: "muted group-people-line" }, M.tn("cross.people", {
      people: listed(view.participants.map((p) => {
        const ref = M.dom.memberRef(ctx, p.member_id, { instance: null });
        const marks = p.kind === "agent" ? projectMarks(ctx, p.projects) : null;
        return marks ? h("span", { class: "cross-person" }, ref, " ", marks) : ref;
      })),
    }));

    let manageOpen = false;
    let renameDraft = null;
    let agentList = null;
    function manage() {
      if (closed() || !owner() || view.access !== "participant") return null;
      const box = h("details", { class: "group-manage" }, h("summary", null, M.t("group.manage.title")));
      if (manageOpen) box.setAttribute("open", "");
      box.addEventListener("toggle", () => { manageOpen = box.hasAttribute ? box.hasAttribute("open") : manageOpen; });
      const act = async (busy, failed, done, call, after, naming) => {
        status.busy(busy);
        try {
          await call();
        } catch (err) {
          status.fail(failed, said(err, naming));
          return;
        }
        if (after) { after(); return; }
        await refreshView();
        status.ok(done);
        status.el.focus();
      };
      const name = h("input", { id: "cross-rename", maxlength: "200", autocomplete: "off" });
      name.value = renameDraft !== null ? renameDraft : view.title || "";
      name.addEventListener("input", () => { renameDraft = name.value; });
      append(box, h("form", { class: "inline-form", onsubmit: (e) => {
        e.preventDefault();
        act(M.t("group.manage.renaming"), M.t("group.manage.rename_failed"), M.t("group.manage.renamed"),
          () => M.api.patch(base, { title: name.value.trim() || null }).then(() => { renameDraft = null; }));
      } }, h("label", { for: "cross-rename" }, M.t("group.manage.title_label")), name, h("button", { type: "submit", class: "small" }, M.t("group.manage.rename"))));
      const free = (agentList || []).filter((a) => !inChat(a.id) && (a.memberships || []).length);
      if (view.participants.length >= MAX_PEOPLE) {
        append(box, h("p", { class: "muted" }, M.t("cross.refused.too_many", { count: MAX_PEOPLE })));
      } else if (free.length) {
        const pick = h("select", { id: "cross-add" }, free.map((a) => h("option", { value: a.id }, M.t("group.manage.option", { name: a.display_name, handle: a.handle }))));
        pick.value = free[0].id;
        append(box, h("form", { class: "inline-form", onsubmit: (e) => {
          e.preventDefault();
          const who = free.find((a) => a.id === pick.value);
          act(M.t("group.manage.adding"), M.t("group.manage.add_failed"), M.t("group.manage.added", { name: who.display_name }),
            () => M.api.post(base + "/participants", { member_id: pick.value }), null, true);
        } }, h("label", { for: "cross-add" }, M.t("group.manage.add")), pick, h("button", { type: "submit", class: "small" }, M.t("group.manage.add"))),
        h("p", { class: "hint" }, M.t("group.manage.add_hint")));
      }
      append(box, h("ul", { class: "group-members" }, view.participants.filter((p) => p.member_id !== ctx.me.id).map((p) =>
        h("li", null, M.dom.memberRef(ctx, p.member_id), " ", h("button", {
          type: "button", class: "small",
          "aria-label": M.t("group.manage.remove_label", { name: ctx.nameOf(p.member_id) }),
          onclick: () => {
            // Only agents are in a chat across projects, and a removed one reads along nowhere: its own words.
            if (!window.confirm(M.t("cross.manage.remove_confirm", { name: ctx.nameOf(p.member_id) }))) return;
            act(M.t("group.manage.removing"), M.t("group.manage.remove_failed"), M.t("group.manage.removed", { name: ctx.nameOf(p.member_id) }),
              () => M.api.del(base + "/participants/" + encodeURIComponent(p.member_id)));
          },
        }, M.t("group.manage.remove"))))));
      append(box, h("button", { type: "button", class: "danger", onclick: () => {
        if (!window.confirm(M.t("cross.manage.leave_confirm"))) return;
        act(M.t("group.manage.leaving"), M.t("group.manage.leave_failed"), M.t("cross.manage.left"),
          // The page is drawn anew (the chat is closed now); the line is said on it.
          () => M.api.del(base + "/participants/" + encodeURIComponent(ctx.me.id)), () => { if (M.noteOnce) M.noteOnce(M.t("cross.manage.left")); ctx.refresh(); });
      } }, M.t("cross.manage.leave")));
      return box;
    }

    const head = h("div", { class: "group-head" });
    function drawHead() {
      const had = document.activeElement && head.contains(document.activeElement) ? document.activeElement.id : null;
      append(clear(heading), M.dom.isolated(titleOf(ctx, view)));
      section.setAttribute("aria-label", M.t("cross.pane", { title: titleOf(ctx, view) }));
      append(clear(head), people(), manage());
      const again = had && Array.from(head.querySelectorAll("input, select, button")).find((e) => e.id === had);
      if (again) again.focus();
      pane.hintMention();
    }
    async function refreshView() {
      let fresh;
      try {
        fresh = await M.api.get(base);
      } catch (err) {
        // A newer chat opened on Chats meanwhile: this one's answer redraws nothing, as a group chat's.
        if (ctx.stale && ctx.stale()) return;
        if (err.status === 404) { ctx.refresh(); return; }
        pollStatus.fail(M.t("group.fetch_failed"), err);
        return;
      }
      if (ctx.stale && ctx.stale()) return;
      if (fresh.access !== view.access || !!fresh.closed_at !== closed()) { ctx.refresh(); return; }
      view = fresh;
      ctx.memberById = indexMembers(ctx, view);
      drawHead();
    }
    drawHead();
    pane.mount(section,
      h("a", { class: "chat-back", href: "/chats" }, M.t("group.back")),
      h("div", { class: "toolbar" }, heading, P.fullScreen(ctx, section), closed() ? h("span", { class: "flag" }, M.t("group.closed_flag")) : null),
      head);
    profiles(ctx).then((agents) => {
      if (ctx.stale && ctx.stale()) return;
      agentList = agents;
      ctx.agentNames = {};
      agents.forEach((a) => { if (a.display_name) ctx.agentNames[a.id] = a.display_name; });
      ctx.memberById = indexMembers(ctx, view);
      drawHead();
    }).catch((err) => {
      // Without one's agents nobody can be added: said, not hidden (the rest of the chat works).
      if (ctx.stale && ctx.stale()) return;
      agentList = [];
      pollStatus.fail((reason) => M.t("agents.project.read_failed", { reason }), err);
    });
    // The open pane, for Chats to drive (js/chats.js: pull, resync, close).
    return pane;
  }

  M.crossChat = { create, open };
})(window.Maity);
