# Security policy

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private reporting instead:
<https://github.com/projectbin07-stack/print-farm-os/security/advisories/new>.

Include a description, steps to reproduce, and the version you used. Reports are handled on a
best-effort basis by a single maintainer.

## Scope

The design is described in [docs/security.md](docs/security.md). Reports of particular interest:
anything that exposes a printer access code; that reaches the API from another machine or a web
page while it is bound to loopback; that bypasses the API token on a LAN binding; that makes Print
Farm OS send an access code to a host whose certificate fingerprint does not match the pin; or that
makes it send a printer command other than pause, resume or stop.
