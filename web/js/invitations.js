// The person invitations of one's projects in one place (/invite, docs/api.md
// §16.11, §3.4): the projects where the human holds members:admin, the form
// for the one chosen (?project=<owner>/<slug>, as the Team page's Invite user
// links it), and every chosen project's invitations as the list gives them.
// An organisation's invitations (§6.26) are not here.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  M.views.invitations = async function (ctx, root) {
    append(root, h("h2", null, M.t("invitations.title")), h("p", { class: "muted" }, M.t("invitations.hint")));
    // members:admin goes with trust owner or admin (§2.3); the hub decides each call.
    const mine = ctx.me.kind === "human" ? ctx.projects.filter((p) => M.trust.governs(p)) : [];
    if (!mine.length) { append(root, h("p", { class: "muted" }, M.t("invitations.none"))); return; }
    const asked = new URLSearchParams(M.route.current().query || "").get("project");
    let chosen = mine.some((p) => p.full_name === asked) ? asked : mine[0].full_name;
    const pick = h("select", { id: "invitations-project" }, mine.map((p) => h("option", { value: p.full_name }, p.name || p.full_name)));
    pick.value = chosen;
    const formSlot = h("div");
    const others = h("div", { class: "invitations-others" });
    // Each project's context and its two panels (with the form, as a list only), read once for the
    // page: choosing a project again draws them from here. A create or a revoke in one panel drops
    // the project's others, which show the list as it was before; a read that fails is not kept.
    const contexts = new Map(), forms = new Map(), lists = new Map();
    const kept = (map, key, make) => {
      if (!map.has(key)) {
        const made = make();
        map.set(key, made);
        made.catch(() => { if (map.get(key) === made) map.delete(key); });
      }
      return map.get(key);
    };
    // A panel whose invitations read failed (at first, or after a create or a revoke), or a form
    // whose project roles could not be read, is not kept: choosing the project again reads anew.
    // Only that panel is dropped, never a newer one made since.
    const panelOf = (p, pctx, form) => {
      const map = form ? forms : lists;
      let made = null;
      const failed = () => { if (made && map.get(p.full_name) === made) map.delete(p.full_name); };
      const changed = (revoked) => changedIn(p.full_name, made, revoked);
      return kept(map, p.full_name, () => (made = M.invite.invitationsPanel(pctx, form
        ? { heading: M.t("invitations.for_project", { project: p.name || p.full_name }), changed, failed,
          issued: (link) => issuedIn(p.full_name, link) }
        : { heading: p.name || p.full_name, listOnly: true, changed, failed })));
    };
    // Each project's revision, raised by a create or a revoke in one of its panels. The write may
    // answer after another project was chosen, or after the panel was dropped and another made in
    // its place: every panel of the project kept but the writing one is dropped and, where the
    // writing one is not what the page shows now (or is drawing), the page draws again, so the
    // list shows the write. A panel a draw waited for while the revision moved is not shown.
    // Left (another page drawn): a write settling late reads nothing more, draws and focuses nothing.
    let gone = false;
    if (ctx.onDispose) ctx.onDispose(() => { gone = true; });
    const revs = new Map();
    const revOf = (full) => revs.get(full) || 0;
    // The project's form the page shows, though, is not drawn anew for a write of another panel: what
    // the person typed in it since, and the focus in it, would go. It stays and reads its list again.
    function changedIn(full, writer, revoked) {
      if (gone) return;
      revs.set(full, revOf(full) + 1);
      const inPlace = full === chosen && shown && shownMade !== writer && formSlot.contains(shown) && forms.get(full) === shownMade;
      for (const map of [forms, lists]) if (map.has(full) && map.get(full) !== writer && !(inPlace && map.get(full) === shownMade)) map.delete(full);
      // The link of a revoked invitation no longer works: it is shown no more.
      if (revoked && links.has(full)) {
        links.set(full, links.get(full).filter((x) => x.made.id !== revoked));
        paint(full);
      }
      if (inPlace) M.invite.relist(shown);
      else if ((full === chosen ? forms : lists).get(full) !== writer) draw();
    }
    // A link exists once, in the create's answer (§3.4), and stays until the page is left. Every
    // form of a project hands its links here, the page keeps them per project, and the project's
    // form the page shows holds them all, each in a block of its own: a form dropped by another
    // write, or made while a create of an older form was out, still shows every link made. They
    // are kept only here, for this page; never in another project's form.
    const links = new Map();
    // The form shown, and the kept promise it came from (what the maps hold and `changed` names).
    let shown = null, shownMade = null;
    function paint(full) {
      if (gone || full !== chosen || !shown || !formSlot.contains(shown)) return;
      const list = links.get(full) || [];
      M.invite.showIssued(shown, list.map((x) => x.made), list.some((x) => !x.seen));
      list.forEach((x) => { x.seen = true; });
    }
    function issuedIn(full, made) {
      links.set(full, (links.get(full) || []).concat([{ made, seen: false }]));
      paint(full);
    }
    // The chosen project with its form; the others' lists below it. A choice
    // made while a draw still reads starts a new one; the older one stops.
    // A draw the page makes by itself (after a write) takes the form out while it reads: the focus in
    // it is put back when the same form comes back, as the person left it.
    let drawSeq = 0, held = null;
    async function draw() {
      if (gone) return;
      const seq = ++drawSeq;
      const at = document.activeElement;
      if (at && at !== document.body && formSlot.contains(at)) held = at;
      append(clear(formSlot), h("p", { class: "muted" }, M.t("invitations.reading")));
      clear(others);
      for (const p of mine) {
        if (seq !== drawSeq || gone) return;
        let pctx;
        try {
          pctx = await kept(contexts, p.full_name, () => M.projectContext(ctx, p.full_name, M.projectChatLink));
        } catch (err) {
          if (seq !== drawSeq || gone) return;
          append(p.full_name === chosen ? clear(formSlot) : others, h("p", { class: "send-status failed" }, M.t("invitations.project_failed", { project: p.name || p.full_name, reason: err.message })));
          continue;
        }
        // Left, or a newer draw started, while the context was read: no panel is made, so no list read.
        if (seq !== drawSeq || gone) return;
        const rev = revOf(p.full_name);
        const made = panelOf(p, pctx, p.full_name === chosen);
        const panel = await made;
        if (seq !== drawSeq || gone) return;
        if (rev !== revOf(p.full_name)) { draw(); return; }
        if (p.full_name === chosen) {
          append(clear(formSlot), panel);
          shown = panel;
          shownMade = made;
          const back = held;
          held = null;
          if (back && panel.contains(back) && document.activeElement !== back && (!document.activeElement || document.activeElement === document.body)) back.focus();
          paint(p.full_name);
        } else append(others, panel);
      }
    }
    pick.addEventListener("change", () => { chosen = pick.value; draw(); });
    append(root, mine.length > 1 ? h("div", { class: "inline-form" }, h("label", { for: "invitations-project" }, M.t("invitations.project")), pick) : null,
      formSlot, mine.length > 1 ? [h("h3", null, M.t("invitations.others")), others] : null);
    await draw();
  };
})(window.Maity);
