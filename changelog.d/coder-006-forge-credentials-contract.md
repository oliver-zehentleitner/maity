### Added

- docs: the contract for forge write credentials (`docs/api.md` §11.8,
  contracted, not built yet, tsk-jba3579ve828): a human keeps named
  credentials with a memo under `/me/forge/credentials`, assigns them to
  their own agents per project or for all projects
  (`/agents/{id}/forge-credentials`) and sets defaults per project and
  role (`/me/forge/credential-defaults`); a fixed resolution order; who
  sees an agent's forge identity; grant and revoke by the agent's owner
  only, with the step-up for every write that can change which
  credential an agent acts with; the runner as a broker that picks up a
  credential for an approved, active placement, asks the hub which head it may merge under
  `policy.head_approvals`, and drops the token on
  `forge_credential_revoked`; the `single` layout warned, not refused;
  the hub's credentials beside the runner's existing paths. With it
  §2.8.4, §2.9, §1.7, §5.2, §6.2, §6.3, §8.2, §15.5, §15.8, §15.10,
  §18.1, the endpoint index, `docs/architecture.md`, `docs/faq.md` and
  the GitLab agent-side design.
