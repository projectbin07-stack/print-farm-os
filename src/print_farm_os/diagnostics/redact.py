"""Redaction of printer reports before anything is written to disk or returned for sharing.

This module is the privacy boundary of the validation kit. A capture is meant to be attached
to a public issue, so everything that identifies the owner, the network or the printed parts
is replaced **before** a byte is written:

- the printer's own serial, wherever it appears (topics, values, keys, free text);
- other serial-like values (``sn`` of modules and AMS units), hardware ids (RFID tag ids, UUIDs,
  MAC addresses) and user identifiers;
- IP addresses (dotted strings and integers under ``ip``-like keys), host names, Wi-Fi names, URLs;
- anything stored under a key that looks like a token, password or access code;
- anything stored under a key that names a place (time zone, region, coordinates);
- by default the names of prints and files and the cloud ids of tasks and projects.

What the status mapping reads is left untouched: state strings, numbers, temperatures, AMS tray
types and colours, error and HMS codes.

Placeholders are stable inside one :class:`Redactor`: the same input always becomes the same
placeholder, so a delta report still merges onto the report it belongs to and equal names stay
equal. Rules are deliberately broad: when in doubt a value is redacted.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

SERIAL_PLACEHOLDER = "SERIAL-REDACTED"
HOST_PLACEHOLDER = "HOST-REDACTED"
SECRET_PLACEHOLDER = "REDACTED"

# -- which keys are sensitive ---------------------------------------------------------------------
# Keys are matched in lower case. "(^|_)x($|_)" matches x as a whole underscore-separated word.

_SECRET_KEY = re.compile(
    r"token|secret|passw|pwd|access_?code|auth|credential|signature|ttcode|api_?key|private"
    r"|cookie|session_?id|bearer|psk|(^|_)(key|pass|pin|otp)($|_)"
)
_SERIAL_KEY = re.compile(
    r"(^|_)(sn|serial|serial_?number|serial_?no)($|_)|dev_?id|device_?id|printer_?id"
)
_HARDWARE_ID_KEY = re.compile(
    r"(^|_)(mac|bssid|uuid|uid|guid|imei|imsi|iccid|chip_?id|hw_?id|cpu_?id|cert|certificate|crt)"
    r"($|_)"
)
_WIFI_KEY = re.compile(r"ssid|wifi_?name|ap_?name|network_?name")
_USER_KEY = re.compile(
    r"(^|_)(user|username|user_?name|user_?id|nick_?name|nickname|account|email|mail|owner"
    r"|operator|phone|mobile|avatar)($|_)"
)
_DEVICE_NAME_KEY = re.compile(r"^(dev|device|printer|machine)_?name$")
_PLACE_KEY = re.compile(
    r"time_?zone|(^|_)(tz|lat|lon|lng|latitude|longitude|geo|location|city|country|region|locale"
    r"|address|zip|postcode|postal)($|_)"
)
_NET_KEY = re.compile(
    r"(^|_)(ip|ipv4|ipv6|ip_?addr|ip_?address|gateway|gw|dns|host|hostname|server|domain|fqdn)"
    r"($|_)"
)
_URL_KEY = re.compile(r"(^|_)(url|uri|link|endpoint)($|_)")
# Names of prints and files, and cloud ids: redacted unless names are kept.
_NAME_KEYS = frozenset(
    {
        "subtask_name",
        "task_name",
        "gcode_file",
        "file",
        "filename",
        "file_name",
        "file_path",
        "filepath",
        "path",
        "project_name",
        "plate_name",
        "job_name",
        "print_name",
        "design_title",
        "title",
        "model_name",
    }
)
_CLOUD_ID_KEY = re.compile(
    r"^(task|subtask|project|profile|design|model|job|trouble|order|file|bucket)_?id$|^md5$"
)
# "sw_ver", "version", "ota_new_version_number": but not "cover", "driver_note" or "override".
_VERSION_KEY = re.compile(r"(^|_)(ver|version)($|_)")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS = re.compile(r"[\s.\-]+")


def _key_words(key: str) -> str:
    """A key in lower case with its words separated by underscores, whatever its style:
    ``macAddress``, ``mac-address`` and ``mac.address`` all read ``mac_address``."""
    return _SEPARATORS.sub("_", _CAMEL.sub("_", key)).lower()


# -- what sensitive values look like --------------------------------------------------------------

_URL = re.compile(r"\b([A-Za-z][A-Za-z0-9+.\-]{1,15})://[^\s\"'<>]*")
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_MAC = re.compile(r"(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-])")
_IPV6 = re.compile(
    r"(?<![0-9A-Fa-f:])(?:"
    r"(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,6}(?::[0-9A-Fa-f]{1,4}){1,6}"
    r")(?![0-9A-Fa-f:])"
)
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\d)(?!\.\d)")
_PLACEHOLDER = re.compile(
    r"^(?:(?:serial|id|name|device|user|ssid|place|ip|host|mac|email)-\d{1,4}"
    r"(?:\.gcode\.3mf|\.3mf|\.gcode|\.stl|\.step|\.obj)?"
    r"|[A-Za-z][A-Za-z0-9+.\-]*://url-\d+"
    rf"|{SERIAL_PLACEHOLDER}|{HOST_PLACEHOLDER}|{SECRET_PLACEHOLDER})$"
)
_ZEROS = re.compile(r"^0*$")
_KEPT_EXTENSIONS = (".gcode.3mf", ".3mf", ".gcode", ".stl", ".step", ".obj")


class RedactionError(RuntimeError):
    """Something that must not be written was still present after redaction."""


def _is_ipv4(match: re.Match[str]) -> bool:
    """A dotted quad that is an address, not a zero-padded firmware version like 01.04.02.00."""
    for octet in match.groups():
        if int(octet) > 255 or (len(octet) > 1 and octet.startswith("0")):
            return False
    return True


class Redactor:
    """Replaces identifying values in report payloads, topics and free text.

    ``serial`` is the serial of the printer being examined, ``host`` the address it was reached
    at and ``secrets`` values that must never be written (the access code). All three are also
    searched for in every key and value, whatever they are stored under: the serial and the
    secrets as substrings in any letter case, the host as a whole token (so that a short host
    name such as ``a1`` does not eat the middle of a colour code).
    """

    def __init__(
        self,
        *,
        serial: str | None = None,
        host: str | None = None,
        secrets: Iterable[str] = (),
        keep_names: bool = False,
    ) -> None:
        self.keep_names = keep_names
        self.counts: Counter[str] = Counter()
        self._serial = serial.strip() if serial and serial.strip() else None
        self._host = host.strip() if host and host.strip() else None
        self._secrets = sorted({s for s in secrets if s}, key=len, reverse=True)
        self._seen: dict[tuple[str, str], str] = {}
        self._next: Counter[str] = Counter()
        literals: list[tuple[re.Pattern[str], str, str]] = []
        if self._serial:
            literals.append(
                (re.compile(re.escape(self._serial), re.IGNORECASE), SERIAL_PLACEHOLDER, "serial")
            )
        if self._host:
            token = rf"(?<![A-Za-z0-9]){re.escape(self._host)}(?![A-Za-z0-9])"
            literals.append((re.compile(token, re.IGNORECASE), HOST_PLACEHOLDER, "host"))
        for secret in self._secrets:
            literals.append(
                (re.compile(re.escape(secret), re.IGNORECASE), SECRET_PLACEHOLDER, "secret")
            )
        self._literals = literals

    # -- public -----------------------------------------------------------------------------------

    def payload(self, obj: Any) -> Any:
        """A redacted deep copy of a decoded JSON value."""
        return self._walk(obj, key=None, parent=None)

    def topic(self, topic: str) -> str:
        return self.text(topic)

    def text(self, text: str, *, version: bool = False) -> str:
        """Scrub free text: known literals, URLs, e-mail, MAC and IP addresses.

        ``version``: the text is a version number, so a dotted quad in it is not an address.
        """
        text = self.scrub_literals(text)
        text = _URL.sub(self._sub_url, text)
        text = _EMAIL.sub(lambda m: self._placeholder("email", m.group(0)), text)
        text = _MAC.sub(lambda m: self._placeholder("mac", m.group(0).lower()), text)
        text = _IPV6.sub(self._sub_ipv6, text)
        if not version:
            text = _IPV4.sub(self._sub_ipv4, text)
        return text

    def scrub_literals(self, text: str) -> str:
        """Replace the known literals (serial, host, secrets) in a piece of text, nothing else."""
        for pattern, replacement, kind in self._literals:
            text, n = pattern.subn(replacement, text)
            self.counts[kind] += n
        return text

    def scrub(self, obj: Any) -> Any:
        """A copy of a JSON-like value with the known literals removed from keys, strings, numbers.

        Unlike :meth:`payload` it applies no key rules, so it suits documents this tool wrote
        itself (a report, a snapshot), and the result is always valid for ``json.dumps``.
        """
        if isinstance(obj, Mapping):
            return {self.scrub_literals(str(k)): self.scrub(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.scrub(v) for v in obj]
        if isinstance(obj, str):
            return self.scrub_literals(obj)
        if isinstance(obj, bool) or obj is None:
            return obj
        if isinstance(obj, (int, float)):
            return self._number(obj)
        return self.scrub_literals(str(obj))

    def name(self, value: str) -> str:
        """The placeholder a print or file name gets (unchanged when names are kept)."""
        if self.keep_names:
            return self.text(value)
        return str(self._leaf(value, "name"))

    def leaks(self, data: bytes) -> list[str]:
        """Which kinds of literal (serial, host, secret) still occur in ``data``; ideally none."""
        found: list[str] = []
        text = data.decode("utf-8", errors="replace")
        for pattern, _replacement, kind in self._literals:
            if pattern.search(text) and kind not in found:
                found.append(kind)
        return found

    def check_clean(self, data: bytes, what: str) -> None:
        """Refuse to let ``data`` out if a known literal survived redaction."""
        found = self.leaks(data)
        if found:
            raise RedactionError(
                f"redaction self-check failed for {what}: {', '.join(found)} still present; "
                "nothing was written"
            )

    def summary(self) -> dict[str, int]:
        return {k: v for k, v in sorted(self.counts.items()) if v}

    # -- traversal --------------------------------------------------------------------------------

    def _walk(self, value: Any, key: str | None, parent: str | None) -> Any:
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for k, v in value.items():
                ks = str(k)
                category = self._category(ks, parent=key)
                new_key = self.text(ks)
                if category is None:
                    out[new_key] = self._walk(v, ks, key)
                else:
                    out[new_key] = self._leaves(v, category)
            return out
        if isinstance(value, (list, tuple)):
            return [self._walk(v, key, parent) for v in value]
        if isinstance(value, str):
            return self.text(value, version=bool(key and _VERSION_KEY.search(_key_words(key))))
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return self._number(value)
        return self.text(str(value))

    def _category(self, key: str, parent: str | None) -> str | None:
        k = _key_words(key)
        if _SECRET_KEY.search(k):
            return "secret"
        if _SERIAL_KEY.search(k):
            return "serial"
        if _USER_KEY.search(k):
            return "user"
        if _HARDWARE_ID_KEY.search(k):
            return "id"
        if _WIFI_KEY.search(k):
            return "ssid"
        if _DEVICE_NAME_KEY.search(k):
            return "device"
        if _URL_KEY.search(k):
            return "url"
        if _NET_KEY.search(k):
            return "net"
        if _PLACE_KEY.search(k):
            return "place"
        if not self.keep_names:
            # ``name`` inside the firmware module list is a module id ("ota", "esp32"), not a label.
            if k in _NAME_KEYS or (k == "name" and (parent or "").lower() != "module"):
                return "name"
            if _CLOUD_ID_KEY.search(k):
                return "id"
        return None

    def _leaves(self, value: Any, category: str) -> Any:
        """Redact every scalar under a sensitive key, however it is nested."""
        if isinstance(value, Mapping):
            return {self.text(str(k)): self._leaves(v, category) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._leaves(v, category) for v in value]
        return self._leaf(value, category)

    def _leaf(self, value: Any, category: str) -> Any:
        if value is None or isinstance(value, bool):
            return value
        if category == "net":
            return self._net(value)
        if isinstance(value, (int, float)):
            if value == 0:
                return value
            return self._placeholder(category, str(value))
        text = str(value)
        if _ZEROS.match(text.strip()):
            return value  # empty, or all zeros: "no task", "no RFID tag"; nothing to protect
        if _PLACEHOLDER.match(text):
            return text  # already redacted
        if category == "secret":
            self.counts["secret"] += 1
            return SECRET_PLACEHOLDER
        if category == "url":
            m = _URL.match(text)
            scheme = m.group(1) if m else "url"
            return self._url_placeholder(scheme, text)
        if category == "serial" and self._serial and text.lower() == self._serial.lower():
            self.counts["serial"] += 1
            return SERIAL_PLACEHOLDER
        if category == "name":
            lower = text.lower()
            ext = next((e for e in _KEPT_EXTENSIONS if lower.endswith(e)), "")
            return self._placeholder("name", text) + ext
        return self._placeholder(category, text)

    def _net(self, value: Any) -> Any:
        if isinstance(value, (int, float)):
            if value:
                self.counts["ip"] += 1
            return 0  # integer-encoded address; the type is kept
        text = str(value)
        if not text.strip() or _PLACEHOLDER.match(text):
            return value
        m = _URL.match(text)
        if m:
            return self._url_placeholder(m.group(1), text)
        kind = "ip" if (_IPV4.fullmatch(text.strip()) or ":" in text) else "host"
        return self._placeholder(kind, text.strip().lower())

    def _number(self, value: int | float) -> int | float:
        """A number that happens to spell out an all-digit serial or access code is zeroed."""
        digits = str(value)
        for literal in (self._serial, self._host, *self._secrets):
            if literal and literal.isdigit() and literal in digits:
                self.counts["number"] += 1
                return 0
        return value

    # -- placeholders -----------------------------------------------------------------------------

    def _placeholder(self, category: str, original: str) -> str:
        key = (category, original)
        found = self._seen.get(key)
        if found is None:
            self._next[category] += 1
            found = f"{category}-{self._next[category]}"
            self._seen[key] = found
        self.counts[category] += 1
        return found

    def _url_placeholder(self, scheme: str, original: str) -> str:
        key = ("url", original)
        found = self._seen.get(key)
        if found is None:
            self._next["url"] += 1
            found = f"{scheme.lower()}://url-{self._next['url']}"
            self._seen[key] = found
        self.counts["url"] += 1
        return found

    def _sub_url(self, m: re.Match[str]) -> str:
        if _PLACEHOLDER.match(m.group(0)):
            return m.group(0)
        return self._url_placeholder(m.group(1), m.group(0))

    def _sub_ipv4(self, m: re.Match[str]) -> str:
        if not _is_ipv4(m):
            return m.group(0)
        return self._placeholder("ip", m.group(0))

    def _sub_ipv6(self, m: re.Match[str]) -> str:
        text = m.group(0)
        # Needs at least one hex letter group or "::" form with three or more groups, so that
        # clock times such as 12:30:45 are left alone.
        if text.count(":") < 3 and "::" not in text:
            return text
        if "::" not in text and text.count(":") != 7:
            return text
        return self._placeholder("ip", text.lower())


def redact_status(status: Mapping[str, Any], redactor: Redactor) -> dict[str, Any]:
    """A parsed ``PrinterStatus`` dict with its free-text fields redacted like a capture."""
    out = dict(status)
    task = out.get("task_name")
    if isinstance(task, str) and task:
        out["task_name"] = redactor.name(task)
    detail = out.get("link_detail")
    if isinstance(detail, str):
        out["link_detail"] = redactor.text(detail)
    errors = out.get("errors")
    if isinstance(errors, list):
        out["errors"] = [
            {**e, "message": redactor.text(str(e.get("message", "")))}
            if isinstance(e, Mapping)
            else e
            for e in errors
        ]
    return out
