# Security model

Print Farm OS controls physical machines that heat to 300 °C, so its defaults are conservative.

## Network exposure

- The server binds to `127.0.0.1` by default. Only programs on the same PC can reach it.
- While bound to loopback, requests must carry a `Host` of `127.0.0.1`, `localhost` or `[::1]`.
  This blocks DNS-rebinding attacks, in which a web page reaches a local server through a
  hostname the attacker controls.
- Binding to another address (`serve --host 0.0.0.0`) turns on token authentication for every
  `/api/` request. The token is generated on first use and stored in `<data dir>/api-token`.
  Browsers sign in once with `/?token=…`, which sets an `HttpOnly`, `SameSite=Strict` cookie.
  Tokens are compared in constant time.
- There are no user accounts yet. On a LAN binding, anyone who has the token has full control,
  so share it only with operators you trust.

## Printer access codes

- Access codes are stored in the operating system's credential store through `keyring`: Windows
  Credential Manager, macOS Keychain, or Secret Service on Linux. They are never written to the
  database, the logs or an API response. The API only reports `has_access_code`, and
  `tests/test_services.py` and `tests/test_api.py` check that.
- In the API the field is write-only. Omit it to keep the stored code, send `""` to remove it.
- Deleting a printer deletes its code.

## Talking to printers

- Bambu printers present a certificate from Bambu Lab's private CA. Print Farm OS does not ship
  that CA. Instead it **pins the certificate fingerprint on first use**, so it trusts the
  certificate seen on the first connection.
- Before sending the access code, it opens a separate TLS handshake to check the fingerprint. A
  host presenting a different certificate never receives the code. The link shows as
  *untrusted*, and the event log records it. After a legitimate change, such as a mainboard
  replacement, an operator clears the pin (`DELETE /api/v1/printers/{id}/trust`).
- TLS is limited to 1.2 because current printer firmware hangs on 1.3 (a community finding).
- Discovery only listens for SSDP announcements. It sends nothing and needs no credentials.
- Commands are limited to pause, resume and stop. Print Farm OS sends no motion, temperature or
  G-code commands. It refuses commands when the printer reports that Authorization Control
  requires signed commands, and explains how to enable Developer Mode instead.

## Files

- Uploads are stored under their SHA-256 hash, never under the uploaded name. Path components
  are stripped from the name before it is recorded.
- The size limit is 512 MB, and only `.gcode`, `.3mf` and `.stl` files are accepted.
- Files are parsed, never executed. G-code is analysed by gcode-insight and meshes are checked
  by stl-doctor.

## Reporting a vulnerability

See [SECURITY.md](../SECURITY.md).
