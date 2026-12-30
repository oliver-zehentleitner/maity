// The hub's refusals in the reader's language (docs/api.md §6.2): the API stays in
// English, a client translates by `code` and `details.reason`. In English, or with
// no translation yet, the hub's own message stands: it names the case, these only
// the kind. tools/check.py holds this list against the contract's table (§1.3).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const REASONS = {
    // §2.11.4: a write an unconfirmed account waits with, wherever the page makes it. In every
    // language, English too: the owner's words (req-jtr733a4gr5p, (3)), where the hub's English
    // only names what waits. Only on `forbidden`: the 409 of an approval (§16.4) is the admin's.
    address_unconfirmed: (d, code) => (code === "forbidden" ? M.t("error.reason.address_unconfirmed") : undefined),
    email_link: () => M.tOwn("error.reason.email_link"),
    // §6.4: the kind alone; the board says the heads and the count itself (js/board-edit.js).
    head_approvals: () => M.tOwn("error.reason.head_approvals"),
    humans_only: () => M.tOwn("error.reason.humans_only"),
    method_disabled: () => M.tOwn("error.reason.method_disabled"),
    not_a_participant: () => M.tOwn("error.reason.not_a_participant"),
    observer: () => M.tOwn("error.reason.observer"),
    owner_only: () => M.tOwn("error.reason.owner_only"),
    // §2.3 "Own approvals": a move to done of outsiders' work short of its own approvals, with
    // how many it needs (the plural form follows it: the approvals are what it counts) and has.
    own_approvals: (d) => M.tOwn("error.reason.own_approvals", { count: d.needed, counted: d.counted }),
    password_paused: () => M.tOwn("error.reason.password_paused"),
    registration_closed: () => M.tOwn("error.reason.registration_closed"),
    // The second factor (§2.8): said as what is missing, never as missing rights.
    reauthentication_required: () => M.tOwn("error.reason.reauthentication_required"),
    second_factor_enrolment_required: () => M.tOwn("error.reason.second_factor_enrolment_required"),
    second_factor_required: () => M.tOwn("error.reason.second_factor_required"),
    step_up_required: () => M.tOwn("error.reason.step_up_required"),
  };
  const CODES = {
    account_suspended: () => M.tOwn("error.account_suspended"),
    address_unverified: () => M.tOwn("error.address_unverified"),
    admin_address_required: () => M.tOwn("error.admin_address_required"),
    agent_limit: () => M.tOwn("error.agent_limit"),
    alias_limit: () => M.tOwn("error.alias_limit"),
    already_attached: () => M.tOwn("error.already_attached"),
    already_claimed: () => M.tOwn("error.already_claimed"),
    already_linked: () => M.tOwn("error.already_linked"),
    approval_pending: () => M.tOwn("error.approval_pending"),
    asker_not_allowed: () => M.tOwn("error.asker_not_allowed"),
    assign_only: () => M.tOwn("error.assign_only"),
    attachment_quota: () => M.tOwn("error.attachment_quota"),
    attachments_not_configured: () => M.tOwn("error.attachments_not_configured"),
    card_waiting: () => M.tOwn("error.card_waiting"),
    claim_limit: () => M.tOwn("error.claim_limit"),
    code_invalid: () => M.tOwn("error.code_invalid"),
    conflict: () => M.tOwn("error.conflict"),
    conversation_closed: () => M.tOwn("error.conversation_closed"),
    conversation_quota: () => M.tOwn("error.conversation_quota"),
    coordinator_unavailable: () => M.tOwn("error.coordinator_unavailable"),
    credential_in_payload: () => M.tOwn("error.credential_in_payload"),
    credential_revoked: () => M.tOwn("error.credential_revoked"),
    csrf_mismatch: () => M.tOwn("error.csrf_mismatch"),
    database_unavailable: () => M.tOwn("error.database_unavailable"),
    decoder_unavailable: () => M.tOwn("error.decoder_unavailable"),
    dependencies_open: () => M.tOwn("error.dependencies_open"),
    forbidden: () => M.tOwn("error.forbidden"),
    forge_app_missing: () => M.tOwn("error.forge_app_missing"),
    forge_unavailable: () => M.tOwn("error.forge_unavailable"),
    harness_not_offered: () => M.tOwn("error.harness_not_offered"),
    idempotency_mismatch: () => M.tOwn("error.idempotency_mismatch"),
    insecure_transport: () => M.tOwn("error.insecure_transport"),
    instance_assigned: () => M.tOwn("error.instance_assigned"),
    // The owner's limit across all their agents and projects (§6.31 "The owner's instances"),
    // not the membership's: `details.scope` tells them apart.
    instance_quota: (d) => (d && d.scope === "human" ? M.tOwn("error.instance_quota.human") : M.tOwn("error.instance_quota")),
    internal: () => M.tOwn("error.internal"),
    invalid: () => M.tOwn("error.invalid"),
    invalid_transition: () => M.tOwn("error.invalid_transition"),
    jour_fixe_answered: () => M.tOwn("error.jour_fixe_answered"),
    jour_fixe_open: () => M.tOwn("error.jour_fixe_open"),
    jour_fixe_state: () => M.tOwn("error.jour_fixe_state"),
    keep_the_why_not_required: () => M.tOwn("error.keep_the_why_not_required"),
    ktw_not_configured: () => M.tOwn("error.ktw_not_configured"),
    ktw_unavailable: () => M.tOwn("error.ktw_unavailable"),
    last_instance_admin: () => M.tOwn("error.last_instance_admin"),
    lease_active: () => M.tOwn("error.lease_active"),
    mail_not_configured: () => M.tOwn("error.mail_not_configured"),
    maintenance: () => M.tOwn("error.maintenance"),
    maintenance_not_running: () => M.tOwn("error.maintenance_not_running"),
    maintenance_running: () => M.tOwn("error.maintenance_running"),
    memory_full: () => M.tOwn("error.memory_full"),
    method_not_allowed: () => M.tOwn("error.method_not_allowed"),
    milestone_quota: () => M.tOwn("error.milestone_quota"),
    namespace_owner: () => M.tOwn("error.namespace_owner"),
    no_moderator: () => M.tOwn("error.no_moderator"),
    nonce_reused: () => M.tOwn("error.nonce_reused"),
    not_claimed: () => M.tOwn("error.not_claimed"),
    not_found: () => M.tOwn("error.not_found"),
    not_holder: () => M.tOwn("error.not_holder"),
    org_last_owner: () => M.tOwn("error.org_last_owner"),
    org_limit: () => M.tOwn("error.org_limit"),
    project_limit: () => M.tOwn("error.project_limit"),
    paused: () => M.tOwn("error.paused"),
    payload_too_large: () => M.tOwn("error.payload_too_large"),
    pickup_not_allowed: () => M.tOwn("error.pickup_not_allowed"),
    pickup_used: () => M.tOwn("error.pickup_used"),
    placement_exists: () => M.tOwn("error.placement_exists"),
    placement_flapping: () => M.tOwn("error.placement_flapping"),
    placement_quota: () => M.tOwn("error.placement_quota"),
    probe_not_configured: () => M.tOwn("error.probe_not_configured"),
    probe_unavailable: () => M.tOwn("error.probe_unavailable"),
    profile_in_use: () => M.tOwn("error.profile_in_use"),
    project_closed: () => M.tOwn("error.project_closed"),
    project_quota: () => M.tOwn("error.project_quota"),
    provider_unavailable: () => M.tOwn("error.provider_unavailable"),
    rate_limited: () => M.tOwn("error.rate_limited"),
    release_in_flight: () => M.tOwn("error.release_in_flight"),
    release_not_ready: () => M.tOwn("error.release_not_ready"),
    replace_open: () => M.tOwn("error.replace_open"),
    repository_not_offered: () => M.tOwn("error.repository_not_offered"),
    request_claimed: () => M.tOwn("error.request_claimed"),
    request_not_open: () => M.tOwn("error.request_not_open"),
    request_timeout: () => M.tOwn("error.request_timeout"),
    resolve_the_report: () => M.tOwn("error.resolve_the_report"),
    restricted_quota: () => M.tOwn("error.restricted_quota"),
    role_unknown: () => M.tOwn("error.role_unknown"),
    runner_not_attached: () => M.tOwn("error.runner_not_attached"),
    runner_revoked: () => M.tOwn("error.runner_revoked"),
    schema_outdated: () => M.tOwn("error.schema_outdated"),
    secret_key_missing: () => M.tOwn("error.secret_key_missing"),
    self_answer: () => M.tOwn("error.self_answer"),
    signature_invalid: () => M.tOwn("error.signature_invalid"),
    signature_required: () => M.tOwn("error.signature_required"),
    stale_generation: () => M.tOwn("error.stale_generation"),
    takeover_closed: () => M.tOwn("error.takeover_closed"),
    takeover_open: () => M.tOwn("error.takeover_open"),
    takeover_required: () => M.tOwn("error.takeover_required"),
    ticker_duplicate: () => M.tOwn("error.ticker_duplicate"),
    timestamp_skew: () => M.tOwn("error.timestamp_skew"),
    too_few: () => M.tOwn("error.too_few"),
    unauthenticated: () => M.tOwn("error.unauthenticated"),
    upload_expired: () => M.tOwn("error.upload_expired"),
    version_exists: () => M.tOwn("error.version_exists"),
    watch_limit: () => M.tOwn("error.watch_limit"),
    webhook_signature: () => M.tOwn("error.webhook_signature"),
  };

  M.errorWords = (code, details, message) => {
    const reason = details && details.reason;
    const said = (Object.hasOwn(REASONS, reason || "") && REASONS[reason](details, code))
      // A refusal whose reason has no words yet keeps the reason, in brackets, rather than
      // the bare "no rights".
      || (code === "forbidden" && reason && M.tOwn("error.forbidden.reason", { reason }))
      || (Object.hasOwn(CODES, code || "") && CODES[code](details));
    return said || message;
  };

  // The hub's refusal of fields (`invalid` with details.fields, §6.2) said one way
  // (tsk-d2mm4pwvwzza): each refusal of a field in `at` written into its node, the rest
  // returned for the status line.
  //   reasons  { reason: () => words }, or (reason, field) => words; a reason without words
  //            reads as the hub sent it
  //   labels   { field: () => words }; a field without one reads as its key
  //   line     (field, words) => one refusal in the status line; "<label>: <words>" by default
  //   at       { field: node }; only a refusal with a reason is written there, unless atBlank
  //   anyCode  details.fields whatever the code, as the admin's maintenance and mail sections read it
  // null when the refusal names no fields (none, {} or a list); else { message, at }: the refusals not said at a field
  // joined by "; " ("" when there are none), and the nodes written, in the hub's order.
  M.fieldRefusal = (err, opts) => {
    const o = opts || {};
    const fields = o.anyCode ? (err && err.details && err.details.fields) || null : M.dom.invalidFields(err);
    // Only a plain object with at least one field names fields; {} or a list names none.
    if (!fields || typeof fields !== "object" || Array.isArray(fields) || !Object.keys(fields).length) return null;
    const words = (reason, field) => (typeof o.reasons === "function" ? o.reasons(reason, field)
      : o.reasons && Object.hasOwn(o.reasons, reason) ? o.reasons[reason]() : reason);
    const label = (field) => (o.labels && Object.hasOwn(o.labels, field) ? o.labels[field]() : field);
    const rest = [];
    const at = [];
    Object.entries(fields).forEach(([field, reason]) => {
      const said = words(reason, field);
      // A field the hub names with no reason ("", null) is not said at its node: it stays in the
      // rest, so a form that returns once something was said at a field falls back to the
      // save's failure, as the forms' own checks of the reason did. atBlank: the landing
      // editor's way, which wrote any reason at its node.
      const node = o.at && Object.hasOwn(o.at, field) && (reason || o.atBlank) ? o.at[field] : null;
      if (node) { node.textContent = said; at.push(node); } else rest.push(o.line ? o.line(field, said) : label(field) + ": " + said);
    });
    return { message: rest.join("; "), at };
  };
})(window.Maity);
