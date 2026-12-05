// Toward an authenticator app (docs/api.md §2.10, tsk-yksxdpd2pk0m): a human whose second
// factor is the mail (`via: email` in GET /auth/second-factor) sees a banner on every page,
// linking to Security. Its sentence says whether a reset by mail could reach them: the
// instance offers it (`password_reset` in GET /auth/methods) and their own switch is on
// (`email.password_reset`). "Later" hides it until the next sign-in; enrolling TOTP ends it.
// The same banner warns a human with an app whose recovery codes stop working when the hub's
// key rotation ends (`recovery_codes_expiring` in GET /auth/second-factor, §2.8.1,
// tsk-zrq6xd39axpw); new recovery codes end it. The two never hold together: recovery codes
// exist only with an app, and with one the factor is not the mail.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append } = M.dom;
  // The session "Later" was chosen in; a new sign-in is a new session, and the banner is back.
  const LATER = "maity.factor-banner.later";

  // What the banner stands on, kept for a minute at most: three reads on each page would be
  // three calls on every click. Read again before that after a write of this tab that may
  // change it (a switch turned off, TOTP enrolled) and on Security, where the human looks at
  // the factor. Another tab, another device or an admin may change it meanwhile, and a banner
  // that says the mailbox alone signs in must not outlive an app enrolled elsewhere (#1716
  // review): the banner on screen is drawn again once its reads are a minute old, checked every
  // few seconds while the tab is shown, and when the tab is shown again, without waiting for the
  // next page. A redraw that says the same leaves the standing banner, and the focus in it, alone.
  const MAX_AGE_MS = 60000;
  const CHECK_MS = 5000;
  let reading = null;
  let readAt = 0;
  let laterHere = null; // where the browser keeps nothing, "Later" holds for this page load

  function forget() { reading = null; }

  // The banner on screen: its minute's check and the tab's return. here: whether it still
  // stands; redraw: draw it again from fresh reads. keep(null) stops watching.
  let watching = null;
  function unkeep() {
    if (!watching) return;
    window.clearInterval(watching.timer);
    document.removeEventListener("visibilitychange", watching.back);
    watching = null;
  }
  function keep(box, here, redraw) {
    unkeep();
    if (!box) return;
    const again = (due) => {
      if (!here()) { unkeep(); return; }
      if (!due()) return;
      unkeep(); forget(); redraw();
    };
    const back = () => again(() => document.visibilityState === "visible");
    // A hidden tab reads nothing on its intervals (context/refresh.md); shown again, it reads at once.
    const timer = window.setInterval(() => again(() => document.visibilityState !== "hidden"
      && (!reading || M.api.now() - readAt >= MAX_AGE_MS)), CHECK_MS);
    document.addEventListener("visibilitychange", back);
    watching = { timer, back };
  }
  // A write that may change it: the human's mail settings (their switch), the second factor
  // (TOTP enrolled ends the banner), the instance's sign-in settings (the reset offered).
  const MOVES = /^\/(?:me\/notification-settings|auth\/second-factor|admin\/settings\/sign-in)(?:[/?]|$)/;
  function wrote(path) { if (typeof path === "string" && MOVES.test(path)) forget(); }

  function read() {
    if (reading && M.api.now() - readAt >= MAX_AGE_MS) forget();
    if (!reading) {
      readAt = M.api.now();
      reading = (async () => {
        const factor = await M.api.get("/auth/second-factor");
        // Not while the instance has the factor off: new codes would be refused (§2.8.5).
        if (factor && factor.enrolled && !factor.instance_off && factor.recovery_codes_expiring > 0) return { codes: true };
        if (!factor || factor.via !== "email") return null;
        // Either read failing says nothing of the reset: the milder sentence, never a claim.
        const [methods, settings] = await Promise.all([
          M.api.get("/auth/methods").catch(() => null),
          M.api.get("/me/notification-settings").catch(() => null),
        ]);
        const reset = !!(methods && methods.password_reset && settings && settings.email && settings.email.password_reset !== false);
        return { reset };
      })();
      reading.catch(() => { reading = null; });
    }
    return reading;
  }

  function laterFor() {
    try { return window.localStorage.getItem(LATER); } catch (err) { return laterHere; }
  }

  function setLater(sessionId) {
    laterHere = sessionId;
    try { window.localStorage.setItem(LATER, sessionId); } catch (err) { /* this browser keeps nothing */ }
  }

  // The reads started before the page's view runs (tsk-qw08c8ds214g), so that the banner drawn
  // after it finds them under way or done. Nothing is started where banner() would read nothing
  // (Later holds for this session) or read afresh anyway (fresh, on Security).
  function warm(sessionId, fresh) {
    if (fresh || (sessionId && laterFor() === sessionId)) return;
    read().catch(() => {});
  }

  // The banner for this session, or null. sessionId: GET /auth/session's `session_id`;
  // fresh: read again whatever is kept (Security).
  async function banner(sessionId, fresh, onHide) {
    if (sessionId && laterFor() === sessionId) return null;
    if (fresh) forget();
    let state;
    try {
      state = await read();
    } catch (err) {
      return null;
    }
    if (!state) return null;
    const link = h("a", { href: "/account/security" }, state.codes ? M.t("factor_banner.codes_link") : M.t("factor_banner.link"));
    const words = state.codes ? M.tn("factor_banner.codes", { link })
      : state.reset ? M.tn("factor_banner.mailbox_alone", { link }) : M.tn("factor_banner.mailbox", { link });
    const box = h("div", { class: "factor-banner", role: "region", "aria-label": M.t("factor_banner.label") });
    append(box, h("div", { class: "flag" },
      h("p", null, words),
      h("button", { type: "button", class: "small", onclick: () => { if (sessionId) setLater(sessionId); unkeep(); box.remove(); if (onHide) onHide(); } }, M.t("factor_banner.later"))));
    // What it says for whom: a redraw that would say the same keeps the banner standing.
    box.factorKey = [state.codes ? "codes" : state.reset, sessionId || ""].join("|");
    return box;
  }

  M.factorBanner = { banner, forget, wrote, keep, warm };
})(window.Maity);
