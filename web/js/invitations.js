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
    // the project's other one, which shows the list as it was before; a read that fails is not kept.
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
      return kept(map, p.full_name, () => (made = M.invite.invitationsPanel(pctx, form
        ? { heading: M.t("invitations.for_project", { project: p.name || p.full_name }), changed: () => changedIn(p.full_name, true), failed }
        : { heading: p.name || p.full_name, listOnly: true, changed: () => changedIn(p.full_name, false), failed })));
    };
    // Each project's revision, raised by a create or a revoke in one of its panels. The write may
    // answer after another project was chosen: the other panel is dropped and, where it is what
    // the page shows now (or is drawing), the page draws again, so the list shows the write. A
    // panel a draw waited for while the revision moved is not shown.
    const revs = new Map();
    const revOf = (full) => revs.get(full) || 0;
    function changedIn(full, form) {
      revs.set(full, revOf(full) + 1);
      (form ? lists : forms).delete(full);
      if ((full === chosen) !== form) draw();
    }
    // The chosen project with its form; the others' lists below it. A choice
    // made while a draw still reads starts a new one; the older one stops.
    let drawSeq = 0;
    async function draw() {
      const seq = ++drawSeq;
      append(clear(formSlot), h("p", { class: "muted" }, M.t("invitations.reading")));
      clear(others);
      for (const p of mine) {
        if (seq !== drawSeq) return;
        let pctx;
        try {
          pctx = await kept(contexts, p.full_name, () => M.projectContext(ctx, p.full_name, (slug, id) => "/chats/" + M.api.projectPath(slug) + (id ? "/" + encodeURIComponent(id) : "")));
        } catch (err) {
          if (seq !== drawSeq) return;
          append(p.full_name === chosen ? clear(formSlot) : others, h("p", { class: "send-status failed" }, M.t("invitations.project_failed", { project: p.name || p.full_name, reason: err.message })));
          continue;
        }
        const rev = revOf(p.full_name);
        const panel = await panelOf(p, pctx, p.full_name === chosen);
        if (seq !== drawSeq) return;
        if (rev !== revOf(p.full_name)) { draw(); return; }
        if (p.full_name === chosen) append(clear(formSlot), panel);
        else append(others, panel);
      }
    }
    pick.addEventListener("change", () => { chosen = pick.value; draw(); });
    append(root, mine.length > 1 ? h("div", { class: "inline-form" }, h("label", { for: "invitations-project" }, M.t("invitations.project")), pick) : null,
      formSlot, mine.length > 1 ? [h("h3", null, M.t("invitations.others")), others] : null);
    await draw();
  };
})(window.Maity);
