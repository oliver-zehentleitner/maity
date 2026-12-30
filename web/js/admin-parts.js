// The instance admin area's shared parts (js/instance-admin.js and its sections): one list
// read a page at a time by the hub's cursor, one row of buttons that shows one section
// at a time, and M.settingsForm, one settings form's read and save. Each section keeps
// its own words, fields and drawing.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  // A list read a page at a time (docs/api.md §1.4). params(filter): the query of a filter, in
  // the order it is sent; draw(items, { next, before }) draws the list, before being how many
  // items were there before this page (0 for a first page); more: where Load more stands, with
  // its label and class; busy(cursor), done(cursor, before) and failed(err) say a read in the
  // section's own words; idle() says a read still on its way was dropped by stop(). A newer read
  // wins over an older answer still on its way, and so does stop(): once the filter is being
  // changed no answer of the old one draws rows or brings back Load more. A cursor is asked with
  // the filter it was read with, never with what is chosen since.
  M.pagedList = function ({ path, params = () => ({}), limit = 50, draw, more, busy, done, failed, idle }) {
    let items = [];
    let next = null;
    let seq = 0;
    let waiting = false;
    let shown = null;
    const query = (filter, cursor) => {
      const p = new URLSearchParams();
      for (const [k, v] of Object.entries(params(filter))) if (v) p.set(k, v);
      p.set("limit", String(limit));
      if (cursor) p.set("cursor", cursor);
      return path + "?" + p.toString();
    };
    // Load more, or none on the last page.
    function offer() {
      clear(more.into);
      if (next) append(more.into, h("button", { type: "button", class: more.class || null, onclick: () => load(shown, next) }, more.label()));
    }
    async function load(filter, cursor) {
      const mine = ++seq;
      waiting = true;
      if (busy) busy(cursor);
      let page;
      try {
        page = await M.api.get(query(filter, cursor));
      } catch (err) {
        if (mine === seq) { waiting = false; failed(err); }
        return;
      }
      if (mine !== seq) return;
      waiting = false;
      const before = cursor ? items.length : 0;
      items = cursor ? items.concat(page.items) : page.items;
      next = page.next_cursor || null;
      shown = filter;
      draw(items, { next, before });
      offer();
      if (done) done(cursor, before);
    }
    return {
      read: (filter) => load(filter, null),
      // Any change of the filter ends paging of the old one at once, and the read on its way with it.
      stop: () => {
        seq += 1;
        next = null;
        offer();
        if (waiting) { waiting = false; if (idle) idle(); }
      },
      get items() { return items; },
      get next() { return next; },
      get filter() { return shown; },
    };
  };

  // A row of buttons in nav, one per section ([label, node]), that shows one section at a time;
  // the one shown is pressed. Returns pick(index).
  M.sectionTabs = function (nav, sections, chosen) {
    const buttons = sections.map(([label, node], i) => h("button", { type: "button", "aria-controls": node.id, "aria-pressed": "false", onclick: () => pick(i) }, label));
    function pick(index) {
      sections.forEach(([, node], i) => {
        node.hidden = i !== index;
        buttons[i].setAttribute("aria-pressed", String(i === index));
      });
    }
    append(clear(nav), buttons);
    if (sections.length) pick(Math.max(0, chosen || 0));
    return pick;
  };

  // One settings form's read and save (docs/api.md §16.2-§16.5): GET the setting, and on Save
  // send only what changed, asking for the password or a code where the hub requires it
  // (§2.8.4). The form keeps its fields, what it reads from them and how it draws; this keeps the
  // steps every one of them took alike. words: stepUp (what the second factor is asked for) and,
  // where the section says it differently, saving, unchanged and failed, each () => text.
  M.settingsForm = function ({ path, label, status, words }) {
    return {
      // The setting, or null once the failure is said in the section's own status line.
      async read(sentence) {
        try {
          return await M.api.get(path);
        } catch (err) {
          status.fail(sentence || ((reason) => M.t("admin.section_failed", { section: label(), reason })), err);
          return null;
        }
      },
      // The form's onsubmit. collect(): { patch } of what changed, or { bad } (the control to focus, or
      // null) once it said why the form cannot be sent. busy button, line: the status line of the form,
      // slot: where the second factor is asked. refused(err): true once a refusal was said at its
      // fields, so the line says nothing more. shown(err): what the line gets of a failure. saved(answer,
      // patch): the form drawn again from the hub's answer. spent(patch): called whatever happened
      // (a password in the patch is dropped there), on an unchanged form before it returns and on
      // a sent one in the finally block, before saved when the save went through.
      submit({ collect, button, line, slot, refused, shown, saved, spent }) {
        return async (e) => {
          e.preventDefault();
          if (button.disabled) return;
          const got = collect();
          if (got.bad !== undefined) { if (got.bad) got.bad.focus(); return; }
          const patch = got.patch;
          if (!Object.keys(patch).length) { line.ok(words.unchanged ? words.unchanged() : M.t("settings.unchanged")); if (spent) spent(patch); return; }
          button.disabled = true;
          line.busy(words.saving ? words.saving() : M.t("settings.saving"));
          let answer;
          try {
            answer = await M.stepUp.run(() => M.api.patch(path, patch), slot, words.stepUp());
          } catch (err) {
            button.disabled = false;
            if (err.code === "cancelled") line.done();
            else if (refused && refused(err)) line.done();
            else line.fail(words.failed ? words.failed() : M.t("settings.not_saved"), shown ? shown(err) : err);
            return;
          } finally {
            if (spent) spent(patch);
          }
          saved(answer, patch);
        };
      },
    };
  };
  // The hub's refusal of fields said at the fields in at: true when something was said there.
  M.settingsForm.atFields = (err, opts) => {
    const said = M.fieldRefusal(err, opts);
    return !!(said && said.at.length);
  };
  // Where a value comes from, said under it: locked when the environment sets it (nothing to change here).
  const SOURCES = { default: () => M.t("settings.source.default"), admin: () => M.t("settings.source.admin"), env: () => M.t("settings.source.env") };
  M.settingsForm.source = (source) => (Object.hasOwn(SOURCES, source) ? SOURCES[source]() : source);
  M.settingsForm.sourceWords = (v) => (v.source === "env" ? M.t("settings.locked") : M.t("settings.source", { source: M.settingsForm.source(v.source) }));
})(window.Maity);
