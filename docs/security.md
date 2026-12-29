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
- Plate previews are taken from the file only when they are PNG images of at most 4 MB, and are
  served as `image/png`. Nothing else from inside an upload is ever served.

## Backups and restore

- A backup (`print-farm-os backup`, or **Settings → Backup**) is a zip of a consistent database
  snapshot, the uploaded files and the TLS pins. It holds your customers, orders and prices, so
  keep it as you would keep your books. It is not encrypted.
- A backup never contains printer access codes (they stay in the OS credential store), the API
  token or logs. After restoring on another PC, enter the access codes again.
- A backup does contain the farm settings, and so the notification webhook URL. A Discord or
  Slack webhook URL is itself the secret that allows posting to the channel: treat a backup
  accordingly, and create a new webhook if a backup went somewhere it should not have.
- `print-farm-os restore` refuses archives with unexpected entries, absolute paths or `..`,
  archives made by another application, incomplete archives, an empty or foreign database, and
  backups from a newer version. It checks the database before touching anything, and moves the
  current data aside (`before-restore-<time>`) instead of deleting it. If the current data
  cannot be moved (on Windows, when another program has one of its files open), everything is
  put back and the restore reports that nothing was changed.
- A backup is written under a temporary name and renamed when it is complete, so a backup that
  failed half-way does not leave a file that looks like one.
- Before every database upgrade a snapshot is written to `<data dir>/backups` automatically.
- One server runs per data directory. A second start is refused and told where the first one is
  running, so two processes never write the same database.

## Diagnostics and validation reports

- `print-farm-os validate` and `GET /api/v1/printers/{id}/diagnostics` redact before anything is
  written: the serial, the address, the access code, other serials, network names and addresses,
  account identifiers, and (unless asked otherwise) print and file names. The written files are
  searched once more for the serial, the address and the access code, and nothing is written if
  one is found. The rules and their limits are listed in
  [hardware-validation.md](hardware-validation.md): read a report before sharing it.
- `validate` takes the access code from a prompt or the `PFOS_ACCESS_CODE` environment variable,
  never from a command-line option, and does not store it.
- `validate` only reads: it sends the same single status request the app sends on connecting,
  and a test asserts that its capture code contains no other publish.

## Notifications and documents

- A webhook is a URL you choose; events are sent only there. The log names only its host,
  never its path, because the path of a Discord or Slack webhook is its secret. Messages contain event text such as
  printer and job names. For a public service such as ntfy.sh, pick a topic name that cannot be
  guessed, because anyone who knows the topic can read it.
- Quotes and order confirmations are self-contained HTML without scripts. Every value in them is
  escaped. Costs, margins and internal notes are never included.

## Reporting a vulnerability

See [SECURITY.md](../SECURITY.md).
