# 9. Security

## Authentication and roles
* Users sign in with a password and receive a JWT. Roles are ordered **viewer < operator < admin**: viewers read, operators create and
  manage jobs/assets/shipments, admins manage users, workers, settings and read the audit log. The access level of every endpoint is in
  the [API reference](12-api-reference.md).
* Sign-in attempts are throttled: repeated failures for the same `username|ip` within 300 s return HTTP 429.
* **Production refuses to start** without `SECRET_KEY`, and without `ADMIN_PASSWORD` on the first start (`ENV=production`).
* Browser features that cannot send headers (SSE, `<img>`, WebGL) use a short-lived **download token** valid for GET only.

## Worker authentication
Each worker has its own opaque token, stored server-side only as a SHA-256 digest. Every lease has another token that events, uploads
and completion must present; a worker that lost its lease gets HTTP 409. Revoking a worker invalidates its token immediately.

## Data in and out
* The API never executes code or shell commands from requests.
* Uploads: allow-listed types, size caps (`ASSETFORGE_MAX_UPLOAD_MB`, `ASSETFORGE_MAX_ARCHIVE_GB`), SHA-256 on every part, path-traversal
  protection, free-space check.
* Archive import is done **in memory**, never extracting to disk, and defends against traversal, symlinks, encrypted members, zip bombs
  and lying headers (see [Hank Assets](05-hank-assets.md)). Images are re-encoded as PNG without metadata.
* Completion is accepted only after the server re-hashes and re-parses the files (see [Architecture](02-architecture.md)).

## Isolation
Jobs run in subprocesses with a timeout and a private temp directory. Worker containers drop all capabilities
(`--cap-drop ALL`), set `no-new-privileges`, and the engine weights are mounted **read-only**. The Python Pixal3D worker has no network
(`network_mode: none`).

**Scripts written by an AI** (`agent.object`) are treated as hostile: a picture could carry instructions for the model. They run only inside a kernel
sandbox (Landlock, seccomp and resource limits) that the script cannot leave: no network, no environment, no other process or program, no files outside
its folder, no links or pipes for the worker to trip over. A worker whose kernel cannot enforce all of it does not offer the job type. The quick check of
the script before the run only gives clearer errors; it is not the protection.

## Secrets
* Keep `SECRET_KEY`, `ADMIN_PASSWORD`, worker tokens and the gateway key out of git. `.env*` files hold them; `backup.sh` copies `.env`
  into a mode-700 directory.
* This repository is public: never commit addresses, credentials, key files or panel passwords. If a secret leaks, rotate it (new tokens,
  new `SECRET_KEY` invalidates all sessions) and clean the history.
* Logs are cleaned before they are written: keys, passwords, tokens and `Authorization` values are replaced, and query strings are never logged.
  Only administrators can read the server log in the dashboard.

## Reporting a vulnerability
Open a private security advisory on the GitHub repository (Security tab) or contact the maintainers through the HowTo Software
organisation. Do not post exploit details in a public issue.

## Known limitations
* No SSO/2FA; use a reverse proxy with TLS in front of the API on any untrusted network.
* The database schema has no migration tool yet; back up before updating.
* Third-party model licences are the operator's responsibility ([Engines and AI](06-engines-and-ai.md)).
