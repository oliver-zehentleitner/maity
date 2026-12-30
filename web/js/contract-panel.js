// The contract's section on a contract card (docs/api.md §6.8): the text
// stays in the repository, the hub reads it on request and the card shows
// it — the heading's section as Markdown, the commit it was read at, when,
// and the forge's page for the file. Folded until opened, so the board
// reads nothing for a card nobody looks at; Refresh reads again. The text
// is the repository's and untrusted (§6.14): no mentions, no ids made into
// links, its links as the Markdown renderer allows them. When the hub
// cannot resolve it, the card's path and section are shown with the hub's
// code — never an older text. Whoever may edit the card (holder, creator,
// tasks:admin) changes the path and the section here.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, safeUrl } = M.dom;

  // The default file, the line that says what was read and the paragraph that says why
  // nothing is, are the whole contract's (js/contract.js, M.contractView), read when
  // drawn: that file loads after this one.
  const defaultPath = () => M.contractView.DEFAULT_PATH;

  // Cards whose panel was open when their place was saved: the board draws
  // them anew from the hub's answer, and the panel opens again with them.
  const reopen = new Set();

  // onSaved(updated, focusId): the board redraws the card from the hub's answer.
  function panel(ctx, c, onSaved) {
    const k = c.contract;
    const where = (k.path || defaultPath()) + (k.section ? " § " + k.section : "");
    const body = h("div", { class: "contract-body", "aria-live": "polite" });
    const status = M.statusLine();
    let loaded = false;
    // Refresh is a small text button in the line that says what was read
    // (the designer's pass part 3), not a row of its own.
    const refresh = () => h("button", { type: "button", class: "link-button contract-refresh", onclick: () => read() }, M.t("contract.refresh"));

    async function read() {
      loaded = true;
      append(clear(body), h("p", { class: "muted" }, M.t("contract.reading")));
      let s;
      try {
        s = await M.api.get(ctx.base + "/tasks/" + encodeURIComponent(c.id) + "/contract");
      } catch (err) {
        const fields = (err.details && err.details.fields) || {};
        const code = fields["contract.section"] || fields["contract.path"] || err.code || "error";
        append(clear(body), M.contractView.unresolved(where, code, err, refresh));
        return;
      }
      const url = safeUrl(s.url);
      append(clear(body),
        M.contractView.meta(s, refresh, wholeLink(ctx, k)),
        h("div", { class: "md contract-text" }, M.markdown(s.text)),
        s.truncated ? h("p", { class: "flag" }, url
          ? M.tn("contract.truncated.link", { link: h("a", { href: url, rel: "noopener noreferrer", target: "_blank" }, M.t("contract.truncated.open")) })
          : M.t("contract.truncated")) : null);
    }

    // Where the section is read from changes rarely: its form waits behind
    // Change source, so the card shows the text, not an editor.
    const place = M.boardEdit.editable(ctx, c) ? placeForm(ctx, c, onSaved, status) : null;
    const change = place ? h("button", { type: "button", class: "link-button contract-change", "aria-expanded": "false",
      onclick: () => {
        place.hidden = !place.hidden;
        change.setAttribute("aria-expanded", String(!place.hidden));
        if (!place.hidden) place.querySelector("input").focus();
      } }, M.t("contract.change")) : null;
    if (place) place.hidden = true;
    const box = h("details", { class: "contract-section" },
      h("summary", null, M.tn("contract.summary", { where: h("code", null, where) })),
      body,
      change ? h("p", { class: "contract-change-row" }, change) : null,
      place,
      status.el);
    box.addEventListener("toggle", () => { if (box.open && !loaded && k.section) read(); });
    if (!k.section) append(body, h("p", { class: "muted" }, M.t("contract.none")));
    // Without a section the form is what there is to do: open at once.
    if (place && !k.section) { place.hidden = false; change.setAttribute("aria-expanded", "true"); }
    if (reopen.delete(c.id)) {
      box.open = true;
      if (k.section) read();
    }
    return box;
  }

  // The section in the whole contract (§6.8): only for a card whose file is
  // the one the project's setting names, and a section that is a number, as
  // its anchor `s-<number>` is. A number two headings share anchors
  // neither; the card's own read already says `ambiguous_in_file` then.
  function wholeLink(ctx, k) {
    const path = k.path || defaultPath();
    if (!k.section || !/^\d+(\.\d+)*$/.test(k.section) || !M.contractView || path !== M.contractView.pathOf(ctx.project)) return null;
    return h("a", { class: "contract-whole-link", href: ctx.link("contract") + "#s-" + k.section }, M.t("contract.meta.whole"));
  }

  // Path and section, as whoever may edit the card sets them (§6.8).
  function placeForm(ctx, c, onSaved, status) {
    const k = c.contract;
    const idOf = (name) => name + "-" + c.id;
    const fallback = defaultPath();
    const path = h("input", { id: idOf("contract-path"), autocomplete: "off", spellcheck: "false", placeholder: fallback });
    path.value = k.path || fallback;
    const section = h("input", { id: idOf("contract-section"), autocomplete: "off", spellcheck: "false", placeholder: "6.20" });
    section.value = k.section || "";
    return h("form", {
      class: "inline-form contract-place",
      onsubmit: async (e) => {
        e.preventDefault();
        const next = { path: path.value.trim() || fallback, section: section.value.trim() || null };
        if (next.path === (k.path || fallback) && next.section === (k.section || null)) return;
        status.busy(M.t("contract.saving"));
        try {
          const updated = await M.api.patch(ctx.base + "/tasks/" + encodeURIComponent(c.id), { contract: next });
          status.done();
          reopen.add(c.id);
          onSaved(updated, idOf("contract-section"));
        } catch (err) {
          status.fail(M.t("contract.not_saved"), M.boardEdit ? M.boardEdit.said(err) : err);
        }
      },
    },
    h("label", { for: idOf("contract-path") }, M.t("contract.file")), path,
    h("label", { for: idOf("contract-section") }, M.t("contract.section")), section,
    h("button", { type: "submit" }, M.t("contract.save")));
  }

  M.contractPanel = { panel };
})(window.Maity);
