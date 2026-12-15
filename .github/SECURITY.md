# Security Policy

We take the security of this project seriously. Thank you for helping keep it and
its users safe.

## Supported Versions

| Version | Supported |
| ------- | --------- |
| Latest  | Yes       |
| Older   | No        |


## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues,
discussions, or pull requests.**

Instead, use one of the private channels below:

- **GitHub private vulnerability reporting** (preferred): open the repository's
  **Security** tab → **Report a vulnerability**
  (<https://github.com/HowTo-Software/application.assetforge/security/advisories/new>).
- **Email:** henry.cahill@howtoosoftware.com

Please include as much of the following as you can:

- The type of issue and the affected component(s) or file(s)
- Step-by-step instructions to reproduce the issue
- Proof-of-concept or exploit code, if available
- The potential impact, including how an attacker might exploit it

## What to Expect

- We will acknowledge your report within **3 business days**.
- We will investigate and keep you informed of our progress.
- We will credit you for the discovery unless you prefer to remain anonymous.
- Please give us a reasonable amount of time to release a fix before any public
  disclosure (coordinated disclosure).

## Secrets & Credentials

- Never commit secrets — passwords, API keys, tokens, connection strings, or
  private keys (`.pem`, `.pfx`, `.p12`, `.key`).
- Supply runtime secrets through environment variables or a secrets manager.
- If a credential is ever exposed, **rotate it immediately** and remove it from
  the git history before it spreads further.
