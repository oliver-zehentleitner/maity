// The project's Files view (docs/api.md §8.7.1, tsk-yn7n6w9snsmm): the attachments counted to the
// reader's share (their own uploads and their agents'), and for a human with members:admin every
// row they may read (who=all); each with its size, uploader, date and a link to its message, a
// row the reader may not read with its size, uploader and date alone. Sorted and paged by the
// hub's cursor, which belongs to the status, who and sort it came with. At the top the reader's
// share against its quota, their own pending uploads, the project's quota for project:admin and
// the totals per human for members:admin, as GET …/attachments/usage answers them. A file is
// deleted after a confirmation (§8.7, "Deleting one", and the agent owner's delete of §8.7.1);
// a refusal is the hub's to say. A file is only ever a download link, never shown (rendering.md).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime, formatAgo } = M.dom;

  const PAGE = 50;
  const sizeOf = (n) => M.attachments.sizeOf(n);
  const offOf = (err) => err && err.status === 409 && err.code === "attachments_not_configured";

  // A human of by_human by name (§8.7.1, the owner's decision req-bycbmc2adczf). The usage's `names`
  // is read with the same answer as by_human, the member list apart from it and maybe earlier, so a
  // deletion `names` reports wins over a member still cached: said so, never by a name or handle.
  // A live member is then named as every view names them; a human who is no member (the owner of an
  // agent here) by the handle of `names`; without names (an older hub) by the handle the name of one
  // of their agents starts with (`<owner>/<handle>`), else by the id.
  function humanRef(ctx, id, names) {
    const named = names && names[id];
    if (named && (named.deleted || !named.handle)) return h("span", { class: "member-ref plain muted", title: id }, M.t("files.by_human.deleted"));
    if (ctx.memberById && ctx.memberById[id]) return M.dom.memberRef(ctx, id);
    if (named) return h("span", { class: "member-ref plain", translate: "no", title: id }, "@" + named.handle);
    const agent = (ctx.members || []).find((m) => m.kind === "agent" && m.owner_id === id && typeof m.name === "string" && m.name.includes("/"));
    return h("span", { class: "member-ref plain", translate: "no", title: id }, agent ? "@" + agent.name.split("/")[0] : id);
  }

  // The header: the reader's share, their pending uploads, the project's and every human's storage.
  function usagePart(ctx, usage) {
    const mine = usage.mine;
    const full = mine.quota !== null && mine.used >= mine.quota;
    const pending = mine.pending;
    const parts = [
      h("p", { class: "files-share" },
        mine.quota === null ? M.t("files.share_unlimited", { used: sizeOf(mine.used) }) : M.t("files.share", { used: sizeOf(mine.used), quota: sizeOf(mine.quota) }),
        " ", mine.source === "account_override" ? M.t("files.share.account") : M.t("files.share.instance")),
      full ? h("p", { class: "flag files-full" }, M.t("files.share.full")) : null,
      pending && pending.count ? h("p", { class: "muted files-pending" },
        M.t("files.pending", { n: pending.count, count: pending.max_count, used: sizeOf(pending.used), max: sizeOf(pending.max_used) })) : null,
      usage.project ? h("p", { class: "muted files-project" }, usage.project.quota === null
        ? M.t("files.project_unlimited", { used: sizeOf(usage.project.used) })
        : M.t("files.project", { used: sizeOf(usage.project.used), quota: sizeOf(usage.project.quota) })) : null,
    ];
    if (usage.by_human) {
      const col = { who: M.t("files.by_human.column.who"), used: M.t("files.by_human.column.used"), count: M.t("files.by_human.column.count") };
      parts.push(h("section", { class: "files-by-human", "aria-labelledby": "files-by-human-title" },
        h("h3", { id: "files-by-human-title" }, M.t("files.by_human.title")),
        h("p", { class: "muted" }, M.t("files.by_human.hint")),
        usage.by_human.length ? h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-labelledby": "files-by-human-title" },
          h("table", { class: "card-table files-by-human-table", role: "table", "aria-labelledby": "files-by-human-title" },
            h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, [col.who, col.used, col.count].map((t) => h("th", { scope: "col", role: "columnheader" }, t)))),
            h("tbody", { role: "rowgroup" }, usage.by_human.map((x) => h("tr", { role: "row", "data-human": x.human },
              h("th", { scope: "row", role: "rowheader", "data-label": col.who }, humanRef(ctx, x.human, usage.names)),
              h("td", { role: "cell", "data-label": col.used }, sizeOf(x.used)),
              h("td", { role: "cell", "data-label": col.count }, M.fmt.number(x.count)))))))
          : h("p", { class: "muted" }, M.t("files.by_human.none"))));
    }
    return parts;
  }

  M.views.files = async function (ctx, root) {
    const status = M.statusLine();
    status.el.setAttribute("tabindex", "-1");
    const usageBox = h("div", { class: "files-usage" });
    const listBox = h("div", { class: "files-list" });
    const more = h("div", { class: "actions" });
    const select = (id, options) => {
      const el = h("select", { id }, options.map(([value, label]) => h("option", { value }, label)));
      el.value = options[0][0];
      return el;
    };
    const statusPick = select("files-status", [["all", M.t("files.status.all")], ["attached", M.t("files.status.attached")], ["pending", M.t("files.status.pending")]]);
    const whoPick = select("files-who", [["mine", M.t("files.who.mine")], ["all", M.t("files.who.all")]]);
    const sortPick = select("files-sort", [["newest", M.t("files.sort.newest")], ["oldest", M.t("files.sort.oldest")], ["size", M.t("files.sort.size")]]);
    const field = (id, label, control) => h("div", { class: "field-stack" }, h("label", { for: id }, label), control);
    // Who=all is offered where the hub answered by_human: to a human with members:admin alone.
    const whoField = field("files-who", M.t("files.filter.who"), whoPick);
    whoField.hidden = true;
    const filters = h("form", { class: "files-filter", onsubmit: (e) => { e.preventDefault(); load(null); } },
      field("files-status", M.t("files.filter.status"), statusPick), whoField, field("files-sort", M.t("files.filter.sort"), sortPick));
    const off = () => { clear(usageBox); clear(listBox); clear(more); filters.hidden = true; append(listBox, h("p", { class: "muted" }, M.t("attach.admin.off"))); };
    append(root, h("h2", null, M.t("files.title")), h("p", { class: "muted" }, M.t("files.intro")), usageBox, filters, status.el, listBox, more);

    let disposed = false;
    if (ctx.onDispose) ctx.onDispose(() => { disposed = true; });
    let rows = [];
    let next = null;
    let shown = null;
    let seq = 0;
    // The filter's generation: a filter change starts a new one, and a pager or delete of an older
    // one does nothing to the list any more (review round 1 of PR 2865).
    let gen = 0;

    async function loadUsage() {
      let usage;
      try {
        usage = await M.api.get(ctx.base + "/attachments/usage");
      } catch (err) {
        if (disposed) return;
        if (offOf(err)) { off(); return; }
        append(clear(usageBox), h("p", { class: "send-status failed" }, M.t("files.usage_failed", { reason: err.message || err.code })));
        return;
      }
      if (disposed) return;
      append(clear(usageBox), usagePart(ctx, usage));
      whoField.hidden = !usage.by_human;
      if (whoField.hidden) whoPick.value = "mine";
    }

    const filterNow = () => ({ status: statusPick.value, who: whoField.hidden ? "mine" : whoPick.value, sort: sortPick.value });
    // who is always named, so status=pending reads the files view's list too (§8.7.1).
    const query = (f, cursor) => {
      const p = new URLSearchParams();
      p.set("status", f.status);
      p.set("who", f.who);
      p.set("sort", f.sort);
      p.set("limit", String(PAGE));
      if (cursor) p.set("cursor", cursor);
      return ctx.base + "/attachments?" + p.toString();
    };

    // A pending row carries expires_at, a sent one never; a row the reader may not read has no name.
    const isPending = (a) => !!a.expires_at;
    function confirmText(a) {
      if (!a.readable) {
        const facts = { size: sizeOf(a.size), when: formatTime(a.uploaded_at) };
        return isPending(a) ? M.t("files.delete.confirm_unreadable_pending", facts) : M.t("files.delete.confirm_unreadable", facts);
      }
      return isPending(a) ? M.t("files.delete.confirm_pending", { name: a.name }) : M.t("files.delete.confirm", { name: a.name });
    }

    async function remove(a, button) {
      if (!window.confirm(confirmText(a))) return;
      button.disabled = true;
      const g = gen;
      status.busy(M.t("files.deleting"));
      try {
        await M.api.del(ctx.base + "/attachments/" + encodeURIComponent(a.id));
      } catch (err) {
        if (disposed) return;
        if (offOf(err)) { off(); return; }
        button.disabled = false;
        status.fail(M.t("attach.not_deleted"), err);
        status.el.focus();
        return;
      }
      if (disposed) return;
      // Under a newer filter the list is that filter's, read anew: the old row is not drawn back.
      if (g === gen) {
        rows = rows.filter((x) => x !== a);
        draw();
      }
      status.done();
      append(status.el, h("span", { class: "ok" }, M.t("attach.admin.deleted")));
      status.el.focus();
      loadUsage();
    }

    function nameCell(a) {
      if (!a.readable) return h("span", { class: "muted files-unreadable" }, M.t("files.unreadable"));
      const dl = M.api.attachmentUrl(ctx.slug, a.id, true);
      return dl ? h("a", { href: dl, download: a.name, class: "attach-link" }, a.name) : h("span", { class: "attach-name" }, a.name);
    }
    function whereCell(a) {
      if (isPending(a)) return h("span", { class: "muted" }, M.t("files.where.pending", { ago: formatAgo(a.expires_at) }));
      if (!a.readable || a.message_seq === null || a.message_seq === undefined) return "—";
      // The event's page opens the message where it lives, a chat or the project's messages (js/event.js).
      return h("a", { href: ctx.link("events", String(a.message_seq)), "aria-label": M.t("files.where.label", { name: a.name }) },
        a.conversation_id ? M.t("files.where.chat") : M.t("files.where.messages"));
    }
    function deleteButton(a) {
      const label = a.readable ? M.t("attach.delete.label", { name: a.name }) : M.t("files.delete.label_unreadable", { size: sizeOf(a.size), when: formatTime(a.uploaded_at) });
      const button = h("button", { type: "button", class: "small", "aria-label": label, onclick: () => remove(a, button) }, M.t("attach.delete"));
      return button;
    }

    function draw() {
      clear(listBox);
      clear(more);
      if (!rows.length) { append(listBox, h("p", { class: "muted files-none" }, M.t("files.none"))); return; }
      const col = { name: M.t("files.column.name"), size: M.t("files.column.size"), by: M.t("files.column.by"), at: M.t("files.column.at"),
        where: M.t("files.column.where"), actions: M.t("files.column.actions") };
      append(listBox,
        h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": M.t("files.title") },
          h("table", { class: "card-table files-table", role: "table", "aria-label": M.t("files.title") },
            h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
              [col.name, col.size, col.by, col.at, col.where, col.actions].map((t) => h("th", { scope: "col", role: "columnheader" }, t)))),
            h("tbody", { role: "rowgroup" }, rows.map((a) => h("tr", { role: "row", "data-attachment": a.id, class: a.readable ? "" : "unreadable" },
              h("th", { scope: "row", role: "rowheader", "data-label": col.name, tabindex: "-1" }, nameCell(a)),
              h("td", { role: "cell", "data-label": col.size }, sizeOf(a.size)),
              h("td", { role: "cell", "data-label": col.by }, M.dom.memberRef(ctx, a.uploaded_by)),
              h("td", { role: "cell", "data-label": col.at }, formatTime(a.uploaded_at)),
              h("td", { role: "cell", "data-label": col.where }, whereCell(a)),
              h("td", { role: "cell", "data-label": col.actions }, deleteButton(a))))))),
        rows.some((a) => !a.readable) ? h("p", { class: "hint" }, M.t("files.unreadable.hint")) : null);
      // Show more belongs to the list it was drawn for: its cursor, its filter and its generation.
      if (next) {
        const g = gen, f = shown, cursor = next;
        append(more, h("button", { type: "button", class: "files-more", onclick: () => { if (g === gen) load(cursor, f); } }, M.t("files.more")));
      }
    }

    // A newer filter wins over an older answer still on its way; the next page asks with the
    // filter it was read with, never with what is chosen since. A filter change drops the old
    // list and its pager at once, so neither its Show more nor its deletes act while the new
    // first page is on its way.
    async function load(cursor, pagerFilter) {
      const mine = ++seq;
      let f = pagerFilter;
      if (!cursor) {
        gen++;
        f = filterNow();
        rows = []; next = null; clear(listBox); clear(more);
      }
      status.busy(M.t("files.loading"));
      let page;
      try {
        page = await M.api.get(query(f, cursor));
      } catch (err) {
        if (disposed || mine !== seq) return;
        if (offOf(err)) { off(); status.done(); return; }
        status.fail(M.t("files.read_failed"), err);
        return;
      }
      if (disposed || mine !== seq) return;
      const before = cursor ? rows.length : 0;
      rows = cursor ? rows.concat(page.items) : page.items;
      next = page.next_cursor || null;
      shown = f;
      draw();
      status.done();
      // Show more is gone or drawn anew: the focus goes to the first new row.
      if (cursor && rows.length > before) {
        const first = listBox.querySelectorAll("tbody tr")[before];
        if (first) first.querySelector("th").focus();
      }
    }

    [statusPick, whoPick, sortPick].forEach((el) => el.addEventListener("change", () => load(null)));
    await loadUsage();
    if (disposed || filters.hidden) return;
    await load(null);
  };
})(window.Maity);
