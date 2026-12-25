// A menu behind a button (the header's settings and profile menus): a
// real button with aria-haspopup and aria-expanded, items as menuitems.
// Arrow keys, Home and End move between the items; Escape and Tab close
// it, and Escape puts the focus back on the button; a click elsewhere
// closes it too. Items are links (href), actions (onSelect) or a
// disabled note (disabled: true, with why); a link with `target` opens elsewhere. An item with `checkbox: true`
// and `checked` is a switch: it keeps the menu open, so several are
// switched in one go, and the focus stays on it. An item's `key` (data-key) names what it does
// independently of its words, so that a view drawing the menu anew can find the same item again.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;
  let serial = 0;
  // A menu's id is made up anew for every draw: this prefix and the serial. M.isMenuId tells one
  // apart, so a view comparing two draws (js/board.js, M.dom.sameTree) need not know the format.
  const MENU_ID_PREFIX = "menu-";
  const MENU_ID = new RegExp("^" + MENU_ID_PREFIX + "\\d+$");
  M.isMenuId = (value) => MENU_ID.test(value);
  // Each menu by its button, so that a view which draws a menu anew can open the new one where the
  // old one stood open (M.menuOf): the board's redraws that no action of the reader starts.
  const MENUS = new WeakMap();
  M.menuOf = (button) => MENUS.get(button) || null;

  // A menu opens below its button, flush with its end edge (css: .menu): right for the header's menus
  // at the right, not for a button near the other edge (the tabs menu after a short tab row). Only a
  // list that would leave the screen is moved (--menu-shift) onto the 16 px gutter .menu's max-width
  // leaves; one that fits stays put. Measured on every open, as --menu-top is (tsk-v8yw7zdynvsf).
  const GUTTER = 16;
  function keepOnScreen(list) {
    const width = document.documentElement && document.documentElement.clientWidth;
    if (!list.getBoundingClientRect || !width) return;
    list.style.removeProperty("--menu-shift");
    const r = list.getBoundingClientRect();
    const shift = r.left < 0 ? GUTTER - r.left : r.right > width ? width - GUTTER - r.right : 0;
    if (shift) list.style.setProperty("--menu-shift", Math.round(shift) + "px");
  }

  // spec: { label (accessible name), face (nodes inside the button), items: [...],
  // listLabel (the list's name, when the button's label carries a state that changes) }
  M.menuButton = function (spec) {
    serial += 1;
    const id = MENU_ID_PREFIX + serial;
    const list = h("ul", { class: "menu", id, role: "menu", "aria-label": spec.listLabel || spec.label });
    list.hidden = true;
    const button = h("button", {
      type: "button",
      class: "menu-button " + (spec.class || ""),
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      "aria-controls": id,
      "aria-label": spec.label,
      title: spec.label,
    }, spec.face);
    const box = h("div", { class: "menu-box" }, button, list);
    let items = [];

    function close(refocus) {
      if (list.hidden) return;
      list.hidden = true;
      button.setAttribute("aria-expanded", "false");
      document.removeEventListener("click", outside, true);
      if (refocus) button.focus();
    }
    function outside(e) {
      if (!box.contains || !box.contains(e.target)) close(false);
    }
    function open(at) {
      clear(list);
      items = [];
      spec.items().forEach((it) => {
        if (it.separator) { append(list, h("li", { role: "separator", class: "menu-sep" })); return; }
        // An item of a choice (checked given) says whether it is the current one.
        const choice = typeof it.checked === "boolean";
        const attrs = { role: choice ? (it.checkbox ? "menuitemcheckbox" : "menuitemradio") : "menuitem", "aria-checked": choice ? String(it.checked) : null,
          tabindex: "-1", class: "menu-item" + (choice && it.checked ? " checked" : ""), title: it.title || null, "data-key": it.key || null };
        let el;
        if (it.disabled) {
          el = h("span", Object.assign(attrs, { "aria-disabled": "true", class: "menu-item disabled" }), it.label,
            it.why ? h("span", { class: "muted" }, " · " + it.why) : null);
        } else if (it.href) {
          // A link to the page shown says so, as the tabs do; one with `target` opens another tab.
          const out = it.target ? { target: it.target, rel: "noopener noreferrer" } : null;
          el = h("a", Object.assign(attrs, { href: it.href, "aria-current": it.current ? "page" : null, onclick: () => close(false) }, out), it.label);
        } else {
          // Back on the button before the action runs: whatever it does next
          // (moves the focus itself, fails, redraws) starts from a visible control.
          const index = items.length;
          el = h("button", Object.assign(attrs, { type: "button", onclick: it.checkbox
            ? () => { it.onSelect(); open(index); }
            : () => { close(true); it.onSelect(); } }), it.label);
        }
        items.push(el);
        append(list, h("li", { role: "none" }, el));
      });
      list.hidden = false;
      keepOnScreen(list);
      // Where the list starts on screen, for the stylesheet: a menu in the sticky header does not
      // scroll away with the page, so a list longer than the room below it scrolls inside itself
      // (css: #header .menu, tsk-hhyccgssr2pr).
      if (list.getBoundingClientRect) list.style.setProperty("--menu-top", Math.max(0, Math.round(list.getBoundingClientRect().top)) + "px");
      button.setAttribute("aria-expanded", "true");
      document.addEventListener("click", outside, true);
      if (items.length) items[typeof at === "number" ? Math.min(at, items.length - 1) : at === "last" ? items.length - 1 : 0].focus();
    }
    const move = (step) => {
      const at = items.indexOf(document.activeElement);
      const next = (at + step + items.length) % items.length;
      items[next].focus();
    };

    button.addEventListener("click", () => (list.hidden ? open("first") : close(true)));
    button.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); open(e.key === "ArrowUp" ? "last" : "first"); }
    });
    list.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); close(true); }
      else if (e.key === "Tab") close(false);
      else if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
      else if (e.key === "Home") { e.preventDefault(); items[0].focus(); }
      else if (e.key === "End") { e.preventDefault(); items[items.length - 1].focus(); }
    });
    const api = { el: box, button, close, open };
    MENUS.set(button, api);
    return api;
  };
})(window.Maity);
