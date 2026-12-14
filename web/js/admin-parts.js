// The instance admin area's shared parts (js/instance-admin.js and its sections): one list
// read a page at a time by the hub's cursor, and one row of buttons that shows one section
// at a time. Each section keeps its own words, fields and drawing.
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
})(window.Maity);
