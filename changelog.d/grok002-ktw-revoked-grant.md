### Fixed

- hub: when a read finds that no source covers a repository any more, such as after a revoked grant, the Keep the Why export `GET /projects/{owner}/{slug}/keep-the-why` and the project view drop the previously kept family instead of serving it during that refusal and later outages. Deleting the owner's token, unlinking a link on a user account, and a token the forge refuses now drop it at once as well.
