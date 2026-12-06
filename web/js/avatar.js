// A member's picture. A generated identicon first: a 5×5 mirrored pattern
// and a hue, both from the member id alone, so every client draws the same
// picture for the same member. Where the member carries an avatar URL the
// page may show (§6.10), that picture replaces it once it has loaded. Built
// as SVG nodes, never from markup. Decorative: the name is always written
// next to it.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const SVG = "http://www.w3.org/2000/svg";

  function svg(tag, attrs) {
    const el = document.createElementNS(SVG, tag);
    Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
    return el;
  }

  // FNV-1a, 32 bits: small, and the same in every browser.
  function fnv(text) {
    let x = 0x811c9dc5;
    for (const ch of String(text)) {
      x ^= ch.codePointAt(0);
      x = Math.imul(x, 0x01000193) >>> 0;
    }
    return x >>> 0;
  }

  // The cells that are on, as [column, row], for columns 0–4 (2–4 mirror 0–2).
  function cells(id) {
    const bits = fnv(id);
    const on = [];
    for (let row = 0; row < 5; row += 1) {
      for (let col = 0; col < 3; col += 1) {
        if ((bits >>> (row * 3 + col)) & 1) {
          on.push([col, row]);
          if (col < 2) on.push([4 - col, row]);
        }
      }
    }
    // An empty pattern would read as a missing picture: one cell at least.
    return on.length ? on : [[2, 2]];
  }

  const hueOf = (id) => fnv(id + "#hue") % 360;

  function identicon(id, size) {
    const box = svg("svg", { class: "avatar-svg", viewBox: "0 0 7 7", width: size, height: size, "aria-hidden": "true", focusable: "false" });
    // The hue as a custom property; the theme sets lightness and background.
    if (box.style && box.style.setProperty) box.style.setProperty("--avatar-h", String(hueOf(id)));
    box.appendChild(svg("rect", { class: "avatar-bg", x: 0, y: 0, width: 7, height: 7, rx: 1.4 }));
    cells(id).forEach(([x, y]) => box.appendChild(svg("rect", { class: "avatar-on", x: x + 1, y: y + 1, width: 1, height: 1 })));
    return box;
  }

  // The side to ask the hub for (§6.10, Sizes): the smallest of its sizes that covers the
  // shown size on this screen (at most twice the CSS pixels). Only the hub's avatar
  // addresses take `s`; a logo or banner is loaded as it is given.
  const SIDES = [32, 64, 128, 256];
  function sized(url, px) {
    if (!/^\/api\/v1\/avatars\//.test(url) || /[?&]s=/.test(url)) return url;
    const ratio = Math.min(Math.max(Number(window.devicePixelRatio) || 1, 1), 2);
    const side = SIDES.find((s) => s >= px * ratio) || 256;
    return url + (url.includes("?") ? "&" : "?") + "s=" + side;
  }

  // Load the picture once its place is near the screen: a page with many avatars (the
  // board) never waits for the ones nobody sees. Without IntersectionObserver or WeakRef,
  // at once. The observer watches only placeholders that are on the page. One that is not
  // (built before its view is mounted, or taken off the page) is held only weakly, so a view
  // that is thrown away keeps nothing alive. It is watched (again) once it is on the page:
  // `sweep` runs after every change of the page (MutationObserver, once per frame) and at
  // every avatar drawn.
  const starts = new WeakMap(); // placeholder -> start, until its picture is started
  const offPage = new Set(); // WeakRefs of placeholders not on the page
  const watched = new Set(); // placeholders on the page, observed
  let observer = null;
  let swept = false;
  function sweep() {
    swept = false;
    watched.forEach((el) => {
      if (el.isConnected !== false) return;
      watched.delete(el);
      observer.unobserve(el);
      offPage.add(new WeakRef(el));
    });
    offPage.forEach((ref) => {
      const el = ref.deref();
      if (!el || !starts.has(el)) { offPage.delete(ref); return; }
      if (el.isConnected === false) return;
      offPage.delete(ref);
      watched.add(el);
      observer.observe(el);
    });
  }
  function soon() {
    if (swept) return;
    swept = true;
    (window.requestAnimationFrame || ((f) => window.setTimeout(f, 16)))(sweep);
  }
  function whenSeen(el, start) {
    if (typeof window.IntersectionObserver !== "function" || typeof window.WeakRef !== "function") { start(); return; }
    if (!observer) {
      observer = new window.IntersectionObserver((entries) => entries.forEach((e) => {
        const go = starts.get(e.target);
        if (!go || !e.isIntersecting) return;
        starts.delete(e.target);
        watched.delete(e.target);
        observer.unobserve(e.target);
        go();
      }), { rootMargin: "200px" });
      if (typeof window.MutationObserver === "function" && document.body) {
        new window.MutationObserver(soon).observe(document.body, { childList: true, subtree: true });
      }
    }
    starts.set(el, start);
    offPage.add(new WeakRef(el));
    soon();
  }

  // The picture for a placeholder that is still waiting for it (smoke tests only).
  const pending = new WeakMap();

  // One loaded picture per sized URL. Every place that shows it gets its
  // own <img>: a node that is on the page stays there, and another place
  // gets a clone, which the browser serves from cache. A redraw reuses the
  // node only when it is off the page. While a load is in flight, every
  // placeholder still in a tree when it arrives is filled. The map drops
  // only a loaded image that has left the page, never a load that has not
  // finished, so the map can sit above its bound until one of those can go
  // (context/rendering.md).
  const REUSE_MAX = 64;
  const made = new Map();
  let turn = 0;
  let inTurn = false;
  function beginTurn() {
    if (inTurn) return;
    inTurn = true;
    turn += 1;
    Promise.resolve().then(() => { inTurn = false; });
  }
  function onPage(node) {
    if (!node) return false;
    if (typeof node.isConnected === "boolean") return node.isConnected;
    for (let n = node; n; n = n.parentNode) {
      if (n === document.body || n === document.documentElement) return true;
    }
    return false;
  }
  function applySize(img, px) {
    img.setAttribute("width", String(px));
    img.setAttribute("height", String(px));
  }
  // A second <img> for a picture this page already has. cloneNode copies
  // the src without a new load; listeners are not copied, so the clone
  // does not run the load that already finished.
  function cloneImage(img, px) {
    const copy = img.cloneNode(false);
    applySize(copy, px);
    return copy;
  }
  function remember(url, entry) {
    if (made.has(url)) made.delete(url);
    made.set(url, entry);
    while (made.size > REUSE_MAX) {
      let drop = null;
      for (const [key, item] of made) {
        if (key === url) continue;
        // In flight, or still showing: dropping it would leave a placeholder
        // that never fills, or take a picture off the page.
        if (item.state === "loaded" && item.img && !onPage(item.img)) { drop = key; break; }
      }
      if (!drop) break;
      made.delete(drop);
    }
  }
  // Placeholders waiting on this load. One not inserted yet is kept until
  // the load (a view builds them, then mounts them). One that had a parent
  // and lost it has been discarded.
  function noteTarget(entry, shown, px) {
    const live = [];
    const prev = entry.targets || [];
    for (let i = 0; i < prev.length; i++) {
      const item = prev[i];
      if (!item || item.el === shown) continue;
      if (item.el.parentNode) { item.mounted = true; live.push(item); continue; }
      if (!item.mounted) live.push(item);
    }
    live.push({ el: shown, px, mounted: !!shown.parentNode });
    entry.targets = live;
    pending.set(shown, entry.img);
  }
  // An <img> for a picture that has already loaded. The remembered node is
  // used only when it is off the page and has not already been handed out
  // in this turn. Otherwise a clone, so a place that is showing it keeps it.
  function placeLoaded(entry, px) {
    beginTurn();
    remember(entry.url, entry);
    const img = entry.img;
    if (!onPage(img) && entry.handed !== turn) {
      applySize(img, px);
      entry.handed = turn;
      return img;
    }
    return cloneImage(img, px);
  }
  function fill(entry) {
    const targets = entry.targets || [];
    entry.targets = [];
    const placeable = [];
    for (let i = 0; i < targets.length; i++) {
      pending.delete(targets[i].el);
      if (targets[i].el && targets[i].el.parentNode) placeable.push(targets[i]);
    }
    let usedOriginal = onPage(entry.img);
    for (let i = 0; i < placeable.length; i++) {
      const item = placeable[i];
      let node;
      if (!usedOriginal) {
        applySize(entry.img, item.px);
        entry.handed = turn;
        node = entry.img;
        usedOriginal = true;
      } else {
        node = cloneImage(entry.img, item.px);
      }
      item.el.parentNode.replaceChild(node, item.el);
    }
  }
  function imageFor(url, px) {
    const entry = made.get(url);
    if (!entry || entry.state !== "loaded" || !entry.img) return null;
    return placeLoaded(entry, px);
  }
  function beginLoad(url, base, shown, px) {
    let img;
    try {
      img = M.dom.h("img", { class: "avatar-img", alt: "", width: String(px), height: String(px), decoding: "async" });
    } catch (refused) {
      return null; // not an image the page may load: the generated one stays
    }
    const entry = { url, base, img, state: "flight", targets: [], handed: 0 };
    const done = (ok) => {
      if (made.get(url) !== entry) return;
      if (!ok) {
        const targets = entry.targets || [];
        for (let i = 0; i < targets.length; i++) pending.delete(targets[i].el);
        entry.targets = [];
        made.delete(url);
        return;
      }
      entry.state = "loaded";
      fill(entry);
    };
    img.addEventListener("load", () => done(true));
    img.addEventListener("error", () => done(false));
    noteTarget(entry, shown, px);
    remember(url, entry);
    img.setAttribute("src", url);
    if (entry.state === "loaded") return placeLoaded(entry, px);
    return null;
  }
  function claim(url, base, shown, px, id) {
    // Being removed while this placeholder waited to be seen: the generated picture stays for
    // now, and the placeholder is noted, so a removal the hub refuses still loads it.
    const gone = removalOf(id, base);
    if (gone) { note(gone, shown, url, px); return null; }
    const entry = made.get(url);
    if (entry && entry.state === "flight") { noteTarget(entry, shown, px); return null; }
    if (entry && entry.state === "loaded") {
      const node = placeLoaded(entry, px);
      if (node && shown.parentNode) shown.parentNode.replaceChild(node, shown);
      return node;
    }
    return beginLoad(url, base, shown, px);
  }

  // Pictures being removed or removed (§6.10: a human's address then answers 404), one per
  // owner: the avatar_url as the hub wrote it, without `s`, and the moment of the removal on
  // this page's own clock. While one stands, nothing asks for that address again: a
  // placeholder that still waits to be seen stays the generated picture, a load in flight is
  // ended (its src taken away, so the browser cancels it; a request that already reached the
  // hub is not called back by that) and its placeholders keep the generated picture, a loaded
  // one is not handed out again, and a member record that still names the address (a view drawn
  // before the removal) draws the generated picture. Images already on the page stay until
  // their view is drawn again.
  //
  // It ends three ways. A removal the hub refused (`revive` with the removal it got from
  // `retire`). An answer of the hub that names the address as current and was asked after the
  // hub answered the removal (`current`, with `clock()` taken before the read): a fresh /me, or
  // the editor's own upload, so the same bytes stored again elsewhere show again. The clock
  // moves on when the DELETE is answered (`settle`), not when it is sent: until then the hub may
  // not have removed anything yet, so an answer asked while the DELETE is out still names the
  // old address and proves nothing; such an answer, and one asked before, changes nothing. A
  // sign-out (`forget`). When it ends, every placeholder it held back that is still on the page
  // loads its picture. At most REMOVED_MAX owners are held; a new removal drops the oldest.
  const REMOVED_MAX = 16;
  const NOTED_MAX = 64;
  const removals = new Map(); // owner id -> { url, at (Infinity until settled), noted: [{ ref, url, px }] }
  let tick = 0;
  const clock = () => tick;
  const weak = (el) => (typeof window.WeakRef === "function" ? new window.WeakRef(el) : { deref: () => el });
  function removalOf(id, base) {
    const r = id ? removals.get(id) : null;
    return r && r.url === base ? r : null;
  }
  function note(r, el, url, px) {
    if (!el || r.noted.length >= NOTED_MAX) return;
    r.noted.push({ ref: weak(el), url, px });
  }
  function retire(id, avatarUrl) {
    if (!id || !avatarUrl) return null;
    const r = { url: avatarUrl, at: Infinity, noted: [] };
    removals.delete(id);
    removals.set(id, r);
    while (removals.size > REMOVED_MAX) removals.delete(removals.keys().next().value);
    Array.from(made).forEach(([key, entry]) => {
      if (entry.base !== avatarUrl) return;
      made.delete(key);
      (entry.targets || []).forEach((item) => { pending.delete(item.el); note(r, item.el, key, item.px); });
      entry.targets = [];
      // Its load and error events find it no longer in the map and do nothing.
      if (entry.state === "flight") entry.img.removeAttribute("src");
    });
    return r;
  }
  // The removal ends: the placeholders it held back that are still on the page load now.
  function end(id, r) {
    if (removals.get(id) !== r) return;
    removals.delete(id);
    r.noted.forEach((item) => {
      const el = item.ref.deref();
      if (el && el.parentNode && onPage(el)) claim(item.url, r.url, el, item.px, id);
    });
    r.noted = [];
  }
  // A removal the hub refused: only the one `retire` returned, not a newer one.
  function revive(id, r) {
    if (r) end(id, r);
  }
  // The hub answered the removal: the clock moves on, and only an answer asked from now on
  // (its clock() at least this value) is newer than the removal.
  function settle(id, r) {
    if (!r || removals.get(id) !== r || r.at !== Infinity) return;
    tick += 1;
    r.at = tick;
  }
  // The hub named avatarUrl as this owner's current address in an answer asked at `since`:
  // only one asked after the removal was answered ends it.
  function current(id, avatarUrl, since) {
    const r = id ? removals.get(id) : null;
    if (!r || r.url !== avatarUrl || typeof since !== "number" || !(since >= r.at)) return;
    end(id, r);
  }
  // Whether a removal of this owner's picture stands that the hub had not answered yet when
  // an answer was asked at `since`: such an answer is older than the removal.
  function outdated(id, since) {
    const r = id ? removals.get(id) : null;
    return !!r && typeof since === "number" && since < r.at;
  }
  function forget() {
    removals.clear();
  }

  // member: { id, avatar_url? }. The generated picture is shown at once; where the member
  // carries a picture the page may load (h() allows only the hub's own images), it is loaded
  // at the size shown and takes the generated one's place once it has arrived. One that
  // does not load (a 404 once the access is gone, §6.10) leaves the generated one. A sized
  // URL already loaded, or in flight, is not requested again. A loaded one is an
  // <img> at this place's size: the remembered node when it is off the page, a
  // clone when that node is already showing somewhere.
  M.avatar = function (member, size) {
    const px = size || 24;
    const shown = identicon(member && member.id ? member.id : "?", px);
    const base = member && member.avatar_url ? member.avatar_url : null;
    const url = base ? sized(base, px) : null;
    if (!url || !M.dom.isOwnImage(url)) return shown;
    const id = member.id || null;
    const gone = removalOf(id, base);
    if (gone) { note(gone, shown, url, px); return shown; }
    const reused = imageFor(url, px);
    if (reused) return reused;
    let ready = null;
    whenSeen(shown, () => { ready = claim(url, base, shown, px, id); });
    if (ready) return ready;
    return shown;
  };
  M.avatar.retire = retire;
  M.avatar.revive = revive;
  M.avatar.settle = settle;
  M.avatar.current = current;
  M.avatar.outdated = outdated;
  M.avatar.clock = clock;
  M.avatar.forget = forget;
  M.avatar.REMOVED_MAX = REMOVED_MAX;
  M.avatar.picture = (placeholder) => pending.get(placeholder) || null;
  // Smoke tests only: whether an owner's address is held back as removed, and how many are.
  M.avatar.retired = (id, avatarUrl) => !!removalOf(id, avatarUrl);
  M.avatar.removals = () => removals.size;
  // Smoke tests only: how many sized URLs the reuse map holds, and whether one is among them.
  M.avatar.held = () => made.size;
  M.avatar.REUSE_MAX = REUSE_MAX;
  M.avatar.cached = (url) => made.has(url);
  // Smoke tests only: how many placeholders are watched or held off the page, and a sweep now.
  M.avatar.watched = () => watched.size;
  M.avatar.offPage = () => offPage.size;
  M.avatar.sweep = sweep;
  M.avatar.sized = sized;
  M.avatar.cells = cells;
  M.avatar.hueOf = hueOf;
})(window.Maity);
