#!/usr/bin/env python3
"""Display read-only BMC data from the dashboard, inventory, or sensors."""

import argparse
import csv
import getpass
import hashlib
import hmac
import ipaddress
import io
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import warnings
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
)


Record = Dict[str, Any]


class QueryError(Exception):
    """A read-only command or its output could not be used."""


NETWORK = (
    "mac_address",
    "ipv4_mode",
    "ipv4_address",
    "ipv6_mode",
    "ipv6_address",
)


def present(value: Optional[str]) -> Optional[str]:
    if not value or value.strip().lower() in {"na", "n/a", "unknown", "-"}:
        return None
    return value.strip()


def keys(text: str) -> Dict[str, str]:
    return {
        key.strip().lower(): value.strip()
        for line in text.splitlines()
        if ":" in line
        for key, _, value in [line.partition(":")]
    }


def csv_rows(
    text: str, columns: Dict[str, Tuple[str, ...]]
) -> List[Dict[str, Optional[str]]]:
    header = None
    seen = set()
    result = []
    width = 0
    try:
        for raw in csv.reader(io.StringIO(text), strict=True):
            if not raw:
                continue
            cells = [cell.strip() for cell in raw]
            if header is None:
                lower = [cell.lower() for cell in cells]
                if lower[0] not in {"id", "record id"}:
                    raise QueryError("Incomplete or unexpected FreeIPMI CSV")
                header = {}
                for name, aliases in columns.items():
                    match = next((a for a in aliases if a in lower), None)
                    if match is None:
                        raise QueryError(f"Missing FreeIPMI column: {name}")
                    header[name] = lower.index(match)
                width = len(cells)
                continue
            if (
                len(cells) != width
                or not cells[0].isdigit()
                or cells[0] in seen
            ):
                raise QueryError("Incomplete or unexpected FreeIPMI CSV")
            seen.add(cells[0])
            result.append(
                {
                    "id": cells[0],
                    **{k: present(cells[i]) for k, i in header.items()},
                }
            )
    except csv.Error as exc:
        raise QueryError(f"Invalid FreeIPMI CSV: {exc}") from exc
    return result


def parse_sensors(text: str) -> List[Dict[str, Optional[str]]]:
    rows = csv_rows(
        text,
        {
            "name": ("name", "sensor name"),
            "state": ("state", "sensor state"),
            "reading": ("reading", "sensor reading"),
            "unit": ("units", "unit"),
            "event_bitmask": ("event", "events"),
        },
    )
    if not rows or any(row["name"] is None for row in rows):
        raise QueryError("No complete sensor list was returned")
    for row in rows:
        event = row["event_bitmask"]
        if (
            row["reading"] is None
            and row["unit"] is None
            and event
            and re.fullmatch(r"(?:0x[0-9a-f]+|[0-9a-f]+h)", event, re.I)
        ):
            row["reading"] = event
    return rows


def parse_lan(text: str, target: str) -> Record:
    sections = {}
    section = None
    for line in text.splitlines():
        tokens = line.strip().split(maxsplit=1)
        if not tokens or tokens[0].startswith("#"):
            continue
        if tokens[0] == "Section" and len(tokens) == 2:
            section = sections.setdefault(tokens[1].lower(), {})
        elif tokens[0] == "EndSection":
            section = None
        elif section is not None and len(tokens) == 2:
            section[tokens[0].lower()] = tokens[1]

    def addresses(section: Dict[str, str]) -> List[str]:
        found = []
        for key, value in section.items():
            # FreeIPMI keys: ipv6_static_address, ipv6_dynamic_address_1.
            if re.fullmatch(r"ipv6_(?:static|dynamic)_address(?:_\d+)?", key):
                item = address(value, 6)
                if (
                    item is not None
                    and not ipaddress.ip_address(item).is_unspecified
                ):
                    found.append(item)
        return found

    candidates = []
    for name in sections:
        # FreeIPMI sections: lan_conf, lan6_conf_channel_1.
        match = re.fullmatch(r"lan6?_conf(_channel_\d+)?", name)
        if match:
            suffix = match[1] or ""
            if suffix not in candidates:
                candidates.append(suffix)
    matched = []
    for suffix in candidates:
        v4 = sections.get("lan_conf" + (suffix or ""), {})
        v6 = sections.get("lan6_conf" + (suffix or ""), {})
        ip4 = address(v4.get("ip_address"), 4)
        ips6 = list(dict.fromkeys(addresses(v6)))
        if target == ip4 or target in ips6:
            origin = present(v4.get("ip_address_source"))
            matched.append(
                dict(
                    mac_address=present(v4.get("mac_address")),
                    ipv4_mode={"Use_DHCP": "DHCP"}.get(origin or "", origin),
                    ipv4_address=ip4,
                    ipv6_mode=None,
                    ipv6_address=ips6 or None,
                )
            )
    if len(matched) != 1:
        raise QueryError(
            "Cannot identify a unique IPMI LAN channel for target"
        )
    return matched[0]


def address(text: Optional[str], version: int) -> Optional[str]:
    if text is None:
        return None
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    return str(addr) if addr.version == version else None


def sel_summary(before: str, records: str, after: str) -> Record:
    fields = keys(before)
    names = (
        "number of log entries",
        "free space remaining",
        "recent addition timestamp",
        "recent erase timestamp",
    )
    updated = keys(after)
    if any(fields.get(name) != updated.get(name) for name in names):
        raise QueryError("SEL changed while reading records")
    count_text = fields.get(names[0], "")
    if not count_text.isdecimal():
        raise QueryError("SEL record count unavailable")
    count = int(count_text)
    free = re.fullmatch(r"(\d+) bytes", fields.get(names[1], ""))
    free_bytes = int(free[1]) if free else None
    if count == 0 and (
        not records.strip()
        or re.fullmatch(r"(?i)no sel entries\.?", records.strip())
    ):
        rows = []
    else:
        rows = csv_rows(records, {"name": ("name", "sensor name")})
    if len(rows) != count:
        raise QueryError(
            f"SEL incomplete: read {len(rows)} of {count} records"
        )
    groups = Counter(row["name"] or "Unnamed" for row in rows)
    # IPMI SEL records occupy 16 bytes (IPMI v2.0, SEL Record Format).
    occupied = count * 16
    # 0xffff means the amount remaining is unspecified.
    capacity = occupied + (free_bytes or 0)
    free_known = free_bytes not in (None, 0xFFFF) and capacity > 0
    return {
        "record_count": count,
        "by_sensor_count": dict(groups),
        "event_share_percent": {
            name: round(100 * n / count, 2) for name, n in groups.items()
        },
        "free_bytes": free_bytes if free_bytes != 0xFFFF else None,
        "free_space_percent": (
            round(100 * (free_bytes or 0) / capacity, 2)
            if free_known
            else None
        ),
        "dashboard_share_percent": (
            {
                name: round(100 * n * 16 / capacity, 2)
                for name, n in groups.items()
            }
            if free_known
            else None
        ),
        "basis": (
            "Derived from IPMI record counts, 16 bytes per record and "
            "reported free bytes; OEM grouping/storage accounting may differ."
        ),
    }


def redfish_path(path: object, *, allow_query: bool = False) -> str:
    # Keep links on this Redfish origin; a prefix check would allow traversal.
    # Accept /redfish/v1/Systems/1, not /redfish/v1/../Managers or //host.
    if not isinstance(path, str):
        raise QueryError("Unexpected Redfish resource link")
    resource, separator, query = path.partition("?")
    if (
        not re.fullmatch(r"/redfish/v1(?:/[A-Za-z0-9_.~-]+)*/?", resource)
        or any(part in {".", ".."} for part in resource.split("/"))
        or (
            separator
            and (
                not allow_query
                or not re.fullmatch(r"[A-Za-z0-9$_.~%=&+,-]{1,2048}", query)
            )
        )
    ):
        raise QueryError("Unexpected Redfish resource link")
    return path


def command(
    argv: Sequence[str],
    *,
    secret: Optional[str] = None,
    fds: Sequence[int] = (),
    timeout: int = 60,
) -> str:
    try:
        result = subprocess.run(
            argv,
            input=secret,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            pass_fds=fds,
            timeout=timeout,
            env=dict(os.environ, LC_ALL="C"),
        )
    except subprocess.CalledProcessError as exc:
        detail = ((exc.output or "") + (exc.stderr or "")).strip()
        if (
            "password invalid" in detail.lower()
            or "username invalid" in detail.lower()
        ):
            reason = "credentials rejected"
        elif argv[0] == "curl" and exc.returncode == 60:
            reason = "TLS certificate validation failed"
        elif argv[0] == "curl" and exc.returncode == 22:
            reason = "HTTP request rejected"
        else:
            reason = f"exit status {exc.returncode}"
        raise QueryError(
            f"{argv[0]}: {reason}" + (f": {detail}" if detail else "")
        ) from exc
    except FileNotFoundError as exc:
        raise QueryError(f"{argv[0]} not installed or not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise QueryError(f"{argv[0]} timed out") from exc
    except OSError as exc:
        raise QueryError(f"Could not run {argv[0]}: {exc.strerror}") from exc
    return result.stdout


class FreeIPMI:
    def __init__(self, fd: int, target: str, cache: str) -> None:
        self.fd = fd
        self.target = target
        self.cache = cache

    def read(self, tool: str, *options: str, timeout: int = 60) -> str:
        target = f"[{self.target}]" if ":" in self.target else self.target
        return command(
            [
                tool,
                "--driver-type=LAN_2_0",
                f"--config-file=/proc/self/fd/{self.fd}",
                "--session-timeout=10000",
                f"--hostname={target}",
                *options,
            ],
            fds=(self.fd,),
            timeout=timeout,
        )

    def network_section(self, section: str) -> str:
        return self.read(
            "ipmi-config",
            "--checkout",
            "--verbose",
            f"--section={section}",
        )

    def sensor_output(self, *options: str) -> str:
        return self.read(
            "ipmi-sensors",
            f"--sdr-cache-directory={self.cache}",
            "--quiet-cache",
            "--output-sensor-state",
            "--comma-separated-output",
            *options,
        )

    def sensors(self) -> List[Dict[str, Optional[str]]]:
        return parse_sensors(self.sensor_output("--output-event-bitmask"))

    def events(self) -> Record:
        before = self.read("ipmi-sel", "--info")
        entries = self.read(
            "ipmi-sel",
            f"--sdr-cache-directory={self.cache}",
            "--quiet-cache",
            "--comma-separated-output",
            timeout=180,
        )
        after = self.read("ipmi-sel", "--info")
        return sel_summary(before, entries, after)


def valid_ipmi_credentials(user: str, password: str) -> bool:
    return (
        len(user) <= 16
        and len(password) <= 20
        and all(
            re.fullmatch(r"[!-~]+", value)
            and not re.search(r"""[#\\'"]""", value)
            for value in (user, password)
        )
    )


@contextmanager
def freeipmi_session(
    target: str, user: str, password: str
) -> Iterator[FreeIPMI]:
    if not valid_ipmi_credentials(user, password):
        raise QueryError(
            "Credentials use unsupported FreeIPMI config characters "
            "or exceed IPMI length limits"
        )
    with tempfile.TemporaryDirectory(prefix="bmc-sdr-") as cache:
        # FreeIPMI needs a config path; an inherited, unlinked fd keeps the
        # password out of process arguments and persistent files.
        with tempfile.TemporaryFile(mode="w+b", dir="/dev/shm") as config:
            os.fchmod(config.fileno(), 0o600)
            config.write(
                f"username {user}\npassword {password}\n".encode("ascii")
            )
            config.flush()
            yield FreeIPMI(config.fileno(), target, cache)


def curl_config(user: str, password: str) -> str:
    if ":" in user or any(
        ord(char) < 32 or ord(char) == 127 for char in user + password
    ):
        raise QueryError(
            "Credentials contain characters unsupported by curl Basic auth"
        )
    value = f"{user}:{password}".replace("\\", "\\\\").replace('"', '\\"')
    return f'user = "{value}"\n'


def validate_tls_name(name: str) -> str:
    if len(name) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label, re.I)
        for label in name.split(".")
    ):
        raise QueryError("--tls-name must be a DNS name from the certificate")
    return name


def peer_certificate(target: str, tls_name: Optional[str]) -> bytes:
    # This connection only retrieves the public certificate, never credentials.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((target, 443), timeout=10) as conn:
            with context.wrap_socket(
                conn, server_hostname=tls_name or target
            ) as tls:
                certificate = tls.getpeercert(binary_form=True)
                if certificate is None:
                    raise QueryError("BMC returned no TLS certificate")
                return certificate
    except OSError as exc:
        raise QueryError(f"Unable to read BMC TLS certificate: {exc}") from exc


def normalize_fingerprint(fingerprint: str) -> str:
    match = re.fullmatch(
        r"(?:sha256[ \t]+fingerprint[ \t]*=[ \t]*)?"
        r"([0-9a-f]{64}|(?:[0-9a-f]{2}:){31}[0-9a-f]{2})",
        fingerprint.strip(),
        re.IGNORECASE | re.ASCII,
    )
    if not match:
        raise QueryError(
            "Expected a SHA-256 certificate fingerprint or OpenSSL output line"
        )
    return match[1].replace(":", "").lower()


def verified_pem(
    target: str, tls_name: Optional[str], fingerprint: str
) -> str:
    expected = normalize_fingerprint(fingerprint)
    der = peer_certificate(target, tls_name)
    actual = hashlib.sha256(der).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise QueryError(
            "BMC certificate fingerprint mismatch; credentials were not sent"
        )
    return ssl.DER_cert_to_PEM_cert(der)


def certificate_file(
    cleanup: ExitStack,
    target: str,
    tls_name: Optional[str],
    fingerprint: str,
) -> str:
    pem = verified_pem(target, tls_name, fingerprint)
    directory = cleanup.enter_context(
        tempfile.TemporaryDirectory(prefix="bmc-cert-")
    )
    path = Path(directory) / "certificate.pem"
    path.write_text(pem, encoding="ascii")
    return str(path)


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        print(
            "Password (input may be echoed):",
            file=sys.stderr,
            flush=True,
        )
        return input()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass("Password: ")


CREDENTIAL_LIFETIME = 2 * 60 * 60


def credential_cache_path() -> Path:
    # Checkbox session-share is persistent and created with permissive modes.
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    session = os.environ.get("PLAINBOX_SESSION_SHARE")
    if not runtime or not session or not os.path.isabs(session):
        raise QueryError("Private runtime and Checkbox session are required")
    try:
        info = os.lstat(runtime)
    except OSError as exc:
        raise QueryError("Private runtime directory is unavailable") from exc
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) & 0o077
    ):
        raise QueryError("Private runtime directory is not owner-only")
    name = hashlib.sha256(os.fsencode(session)).hexdigest()
    return Path(runtime) / f"checkbox-bmc-{name}.json"


def clear_credentials() -> None:
    try:
        credential_cache_path().unlink()
    except FileNotFoundError:
        pass


def save_credentials(
    target: str, user: str, password: str, fingerprint: str
) -> None:
    path = credential_cache_path()
    data = json.dumps(
        {
            "target": target,
            "user": user,
            "password": password,
            "fingerprint": fingerprint,
            "expires": time.time() + CREDENTIAL_LIFETIME,
        }
    )
    if len(data.encode("utf-8")) > 4096:
        raise QueryError("BMC credentials are too large to save")
    fd, temporary = tempfile.mkstemp(
        prefix=".checkbox-bmc-", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(data)
        os.replace(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_credentials() -> Tuple[str, str, str, str]:
    path = credential_cache_path()
    try:
        with os.fdopen(
            os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW),
            "r",
            encoding="utf-8",
        ) as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size > 4096
            ):
                raise QueryError(
                    "Saved BMC credentials have unsafe permissions"
                )
            data = json.load(stream)
    except FileNotFoundError as exc:
        raise QueryError(
            "BMC credentials unavailable; rerun credentials job"
        ) from exc
    except (OSError, ValueError) as exc:
        raise QueryError("Cannot read saved BMC credentials") from exc
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("target"), str)
        or not isinstance(data.get("user"), str)
        or not isinstance(data.get("password"), str)
        or not isinstance(data.get("fingerprint"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", data["fingerprint"])
        or not isinstance(data.get("expires"), (int, float))
        or not data["user"]
        or not data["password"]
    ):
        raise QueryError("Saved BMC credentials are invalid")
    if time.time() >= data["expires"]:
        clear_credentials()
        raise QueryError("BMC credentials expired; rerun credentials job")
    try:
        ipaddress.ip_address(data["target"])
    except ValueError as exc:
        raise QueryError("Saved BMC address is invalid") from exc
    return (
        data["target"],
        data["user"],
        data["password"],
        data["fingerprint"],
    )


def parse_credentials_args(
    argv: Optional[Sequence[str]], prog: Optional[str]
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Save BMC credentials for this Checkbox session.",
    )
    parser.add_argument("--password-stdin", action="store_true")
    parser.add_argument(
        "--tls-name", help="Certificate DNS name; connect to the BMC IP"
    )
    return parser.parse_args(argv)


def credentials_main(
    argv: Optional[Sequence[str]] = None, *, prog: Optional[str] = None
) -> int:
    args = parse_credentials_args(argv, prog)
    try:
        clear_credentials()
        if args.tls_name:
            validate_tls_name(args.tls_name)
        print("BMC IP:", file=sys.stderr, flush=True)
        target = str(ipaddress.ip_address(input().strip()))
        if "%" in target:
            raise ValueError("use a routable IP without a scope identifier")
        print("Username:", file=sys.stderr, flush=True)
        user = input().strip()
        password = read_password(args.password_stdin)
        if not user or not password:
            raise ValueError("username and password must not be empty")
        digest = hashlib.sha256(
            peer_certificate(target, args.tls_name)
        ).digest()
        fingerprint = digest.hex()
        print(
            "Presented BMC certificate SHA-256 fingerprint: "
            + ":".join(f"{byte:02X}" for byte in digest),
            file=sys.stderr,
            flush=True,
        )
        save_credentials(target, user, password, fingerprint)
    except (
        ValueError,
        EOFError,
        getpass.GetPassWarning,
        OSError,
        QueryError,
    ) as exc:
        print(f"Cannot save BMC credentials: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    print("BMC credentials saved for this session.")
    return 0


class Redfish:
    def __init__(
        self,
        target: str,
        user: str,
        password: str,
        ca_file: Optional[str],
        tls_name: Optional[str] = None,
    ) -> None:
        self.target = target
        self.tls_name = validate_tls_name(tls_name) if tls_name else None
        self.address = f"[{target}]" if ":" in target else target
        self.origin = f"https://{self.tls_name or self.address}"
        self.credentials = curl_config(user, password)
        self.ca_file = ca_file

    def get(self, path: str, *, allow_query: bool = False) -> Record:
        argv = [
            "curl",
            "--disable",
            "--config",
            "-",
            "--silent",
            "--show-error",
            "--fail",
            "--basic",
            "--noproxy",
            "*",
            "--globoff",
            "--proto",
            "=https",
            "--connect-timeout",
            "5",
            "--max-time",
            "12",
            "--max-filesize",
            "2097152",
            "--header",
            "Accept: application/json",
        ]
        if self.ca_file:
            argv.extend(["--cacert", self.ca_file])
        if self.tls_name:
            argv.extend(["--resolve", f"{self.tls_name}:443:{self.address}"])
        argv.append(self.origin + redfish_path(path, allow_query=allow_query))
        try:
            data = json.loads(
                command(argv, secret=self.credentials, timeout=15)
            )
        except json.JSONDecodeError as exc:
            raise QueryError("Redfish did not return valid JSON") from exc
        if not isinstance(data, dict):
            raise QueryError("Unexpected Redfish response")
        return data

    def members(self, path: str) -> List[Record]:
        collection = self.get(path)
        members = collection.get("Members")
        if (
            not isinstance(members, list)
            or not 1 <= len(members) <= 16
            or collection.get("Members@odata.nextLink")
        ):
            raise QueryError(
                "Redfish collection is empty, paginated or too large"
            )
        return [self.get(link(member)) for member in members]

    def manager(self) -> Record:
        managers = self.members("/redfish/v1/Managers")
        controllers = [m for m in managers if m.get("ManagerType") == "BMC"]
        if len(controllers) == 1:
            return controllers[0]
        if len(managers) == 1 and not managers[0].get("ManagerType"):
            return managers[0]
        raise QueryError("Cannot identify a unique Redfish BMC manager")

    def network(self, manager: Record) -> Record:
        interfaces = self.members(link(manager.get("EthernetInterfaces")))
        matches = []
        for nic in interfaces:
            if nic.get("InterfaceEnabled") is False:
                continue
            v4 = nic.get("IPv4Addresses") or []
            v6 = nic.get("IPv6Addresses") or []
            targets = [
                row
                for row in v4
                if address(row.get("Address"), 4) == self.target
            ]
            v6_addresses = []
            for row in v6:
                value = address(row.get("Address"), 6)
                if value:
                    v6_addresses.append(value)
            if len(targets) == 1 or self.target in v6_addresses:
                ipv4 = targets[0] if targets else v4[0] if len(v4) == 1 else {}
                dhcp6 = (nic.get("DHCPv6") or {}).get("OperatingMode")
                matches.append(
                    dict(
                        mac_address=nic.get("MACAddress"),
                        ipv4_mode=ipv4.get("AddressOrigin"),
                        ipv4_address=address(ipv4.get("Address"), 4),
                        ipv6_mode={
                            "Stateful": "DHCPv6 (Stateful)",
                            "Stateless": "DHCPv6 (Stateless)",
                        }.get(dhcp6 if isinstance(dhcp6, str) else "")
                        or ipv6_mode(v6),
                        ipv6_address=v6_addresses or None,
                    )
                )
        if len(matches) != 1:
            raise QueryError(
                "Cannot identify a unique Redfish interface for target"
            )
        return matches[0]


def link(resource: object) -> str:
    if not isinstance(resource, dict):
        raise QueryError("Redfish resource link missing")
    return redfish_path(resource.get("@odata.id"))


def ipv6_mode(rows: List[Record]) -> Optional[str]:
    origins = set()
    for row in rows:
        value = address(row.get("Address"), 6)
        if value and not ipaddress.ip_address(value).is_link_local:
            origins.add(row.get("AddressOrigin"))
    if len(origins) == 1:
        origin = next(iter(origins))
        if origin in {"DHCPv6", "Static", "SLAAC"}:
            return origin
    return None


def collect(
    target: str,
    user: str,
    password: str,
    ca_file: Optional[str] = None,
    ipmi_only: bool = False,
    *,
    tls_name: Optional[str] = None,
) -> Record:
    result: Dict[str, Any] = {
        "target": target,
        "firmware": {"version": None, "build_time": None},
        "network": dict.fromkeys(NETWORK),
        "sensors": None,
        "event_log": None,
        "sources": {},
        "diagnostics": {},
    }

    def query(label: str, call: Callable[[], Any]) -> Any:
        try:
            return call()
        except QueryError as exc:
            result["diagnostics"][label] = str(exc)
            return None

    def update(section: str, readings: Record, source: str) -> None:
        for name, value in readings.items():
            if value is not None and result[section][name] is None:
                result[section][name] = value
                result["sources"][f"{section}.{name}"] = source

    if not any(
        shutil.which(tool)
        for tool in ("bmc-info", "ipmi-config", "ipmi-sensors", "ipmi-sel")
    ):
        result["diagnostics"]["FreeIPMI"] = (
            "FreeIPMI commands not on PATH; on Ubuntu run "
            "'sudo apt install freeipmi-tools' on the collection machine"
        )
    elif not valid_ipmi_credentials(user, password):
        result["diagnostics"]["FreeIPMI"] = (
            "Credentials use unsupported FreeIPMI config characters "
            "or exceed IPMI length limits"
        )
    else:
        with freeipmi_session(target, user, password) as ipmi:
            info = query("bmc-info", lambda: keys(ipmi.read("bmc-info")))
            if info is not None:
                update(
                    "firmware",
                    {"version": present(info.get("firmware revision"))},
                    "bmc-info (IPMI revision)",
                )
            if (
                not result["diagnostics"]
                .get("bmc-info", "")
                .startswith("bmc-info: credentials rejected")
            ):
                lan4 = query(
                    "ipmi-config IPv4",
                    lambda: ipmi.network_section("Lan_Conf"),
                )
                lan6 = query(
                    "ipmi-config IPv6",
                    lambda: ipmi.network_section("Lan6_Conf"),
                )
                target_lan = (
                    lan4 if ipaddress.ip_address(target).version == 4 else lan6
                )
                if target_lan:
                    update(
                        "network",
                        query(
                            "IPMI LAN channel",
                            lambda: parse_lan(
                                "\n".join(filter(None, (lan4, lan6))), target
                            ),
                        )
                        or {},
                        "ipmi-config",
                    )
                for field, tool, call in (
                    ("sensors", "ipmi-sensors", ipmi.sensors),
                    ("event_log", "ipmi-sel", ipmi.events),
                ):
                    result[field] = query(tool, call)
                    if result[field] is not None:
                        result["sources"][field] = tool

    if not ipmi_only:
        redfish = query(
            "Redfish credentials",
            lambda: Redfish(target, user, password, ca_file, tls_name),
        )
        manager = (
            query("Redfish manager", redfish.manager) if redfish else None
        )
        if manager:
            # Redfish Manager firmware version can include revision components
            # that the IPMI Get Device ID response cannot express.
            if manager.get("FirmwareVersion"):
                result["firmware"]["version"] = None
            update(
                "firmware",
                {
                    "version": manager.get("FirmwareVersion"),
                    "build_time": manager.get("BuildTime"),
                },
                "Redfish Manager",
            )
            if redfish is not None and any(
                value is None for value in result["network"].values()
            ):
                update(
                    "network",
                    query(
                        "Redfish EthernetInterfaces",
                        lambda: redfish.network(manager),
                    )
                    or {},
                    "Redfish EthernetInterface",
                )

    missing = [
        f"{section}.{field}"
        for section in ("firmware", "network")
        for field, value in result[section].items()
        if value is None and (section, field) != ("firmware", "build_time")
    ]
    for section in ("sensors", "event_log"):
        if result[section] is None:
            missing.append(section)
    if (
        result["event_log"] is not None
        and result["event_log"]["free_space_percent"] is None
    ):
        missing.append("event_log.free_space_percent")
    result["unavailable"] = missing
    return result


def display_text(value: object) -> str:
    if not isinstance(value, (str, int, float)):
        return ""
    return "".join(
        char if char.isprintable() else " " for char in str(value)
    ).strip()


def render_dashboard(result: Record) -> str:
    lines = ["Dashboard"]
    missing = "Information Not Available"
    for title, section, fields in (
        (
            "Firmware Information",
            "firmware",
            (("Firmware version", "version"), ("Build Time", "build_time")),
        ),
        (
            "Network Information",
            "network",
            (
                ("MAC Address", "mac_address"),
                ("V4 Network Mode", "ipv4_mode"),
                ("IPv4 Address", "ipv4_address"),
                ("V6 Network Mode", "ipv6_mode"),
                ("IPv6 Address", "ipv6_address"),
            ),
        ),
    ):
        lines.extend(("", title))
        width = max(len(label) for label, _ in fields) + 1
        for label, key in fields:
            value = result[section].get(key)
            if key == "ipv6_address" and isinstance(value, list):
                value = ", ".join(filter(None, map(display_text, value)))
            lines.append(
                f"  {label + ':':<{width}}  {display_text(value) or '-'}"
            )

    lines.extend(("", "Sensor Monitoring"))
    if result["sensors"]:
        rows = [("Status", "Sensor Name", "Reading")]
        for sensor in result["sensors"]:
            reading = display_text(sensor.get("reading"))
            unit = display_text(sensor.get("unit"))
            if reading and unit:
                reading = f"{reading} {unit}"
            rows.append(
                (
                    display_text(sensor.get("state")) or "-",
                    display_text(sensor.get("name")) or "-",
                    reading or "-",
                )
            )
        status_width = max(len(state) for state, _, _ in rows)
        name_width = max(len(name) for _, name, _ in rows)
        lines.extend(
            f"  {state:<{status_width}}  {name:<{name_width}}  {reading}"
            for state, name, reading in rows
        )
    else:
        lines.append(f"  {missing}")

    lines.extend(("", "Event Log"))
    event_log = result["event_log"] or {}
    shares = (event_log.get("dashboard_share_percent") or {}).items()
    lines.extend(
        f"  {display_text(name)} ({percent:.2f}%)" for name, percent in shares
    )
    free = event_log.get("free_space_percent")
    if free is not None:
        lines.append(f"  Free Space ({free:.2f}%)")
    elif not shares:
        lines.append(f"  {missing}")
    return "\n".join(lines)


def parse_dashboard_args(
    argv: Optional[Sequence[str]], prog: Optional[str]
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Collect Dashboard-equivalent BMC data without visiting "
            "the Web UI."
        ),
    )
    trust = parser.add_mutually_exclusive_group()
    trust.add_argument(
        "--ca-file", help="Trusted CA certificate PEM for Redfish"
    )
    trust.add_argument(
        "--certificate-sha256",
        help=(
            "Independently verified SHA-256 fingerprint of a self-signed "
            "BMC certificate (hex or full OpenSSL output line)"
        ),
    )
    trust.add_argument(
        "--show-fingerprint",
        action="store_true",
        help="Print the presented certificate's SHA-256 fingerprint and exit",
    )
    parser.add_argument(
        "--tls-name",
        help="Certificate DNS name; connect directly to the entered BMC IP",
    )
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read password from stdin (launcher input may be echoed)",
    )
    auth.add_argument(
        "--saved-credentials",
        action="store_true",
        help="Use credentials saved by the Checkbox BMC credentials job",
    )
    parser.add_argument(
        "--ipmi-only", action="store_true", help="Do not query Redfish"
    )
    args = parser.parse_args(argv)
    if args.ipmi_only and (
        args.ca_file
        or args.certificate_sha256
        or args.show_fingerprint
        or args.tls_name
    ):
        parser.error("TLS options cannot be used with --ipmi-only")
    if args.saved_credentials and (args.ca_file or args.certificate_sha256):
        parser.error("TLS trust options cannot be used with saved credentials")
    return args


def dashboard_main(
    argv: Optional[Sequence[str]] = None, *, prog: Optional[str] = None
) -> int:
    args = parse_dashboard_args(argv, prog)
    try:
        if args.tls_name:
            validate_tls_name(args.tls_name)
        with ExitStack() as cleanup:
            credentials = (
                load_credentials() if args.saved_credentials else None
            )
            if credentials is not None:
                target = credentials[0]
            else:
                print("BMC IP:", file=sys.stderr, flush=True)
                target = str(ipaddress.ip_address(input().strip()))
                if "%" in target:
                    raise ValueError(
                        "use a routable IP without a scope identifier"
                    )
            if args.show_fingerprint:
                der = peer_certificate(target, args.tls_name)
                fingerprint = ":".join(
                    f"{byte:02X}" for byte in hashlib.sha256(der).digest()
                )
                print(f"sha256 Fingerprint={fingerprint}")
                return 0
            ca_file = args.ca_file
            if credentials is not None:
                ca_file = certificate_file(
                    cleanup, target, args.tls_name, credentials[3]
                )
            elif args.certificate_sha256:
                ca_file = certificate_file(
                    cleanup, target, args.tls_name, args.certificate_sha256
                )
            if credentials is None:
                print("Username:", file=sys.stderr, flush=True)
                user = input().strip()
                password = read_password(args.password_stdin)
            else:
                user, password = credentials[1:3]
            if not user or not password:
                raise ValueError("username and password must not be empty")
            result = collect(
                target,
                user,
                password,
                ca_file,
                args.ipmi_only,
                tls_name=args.tls_name,
            )
    except (
        ValueError,
        EOFError,
        getpass.GetPassWarning,
        OSError,
        QueryError,
    ) as exc:
        print(f"Cannot collect BMC data: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    print(render_dashboard(result))
    ipmi_lan_errors = {
        "ipmi-config IPv4",
        "ipmi-config IPv6",
        "IPMI LAN channel",
    }
    redfish_recovered_lan = (
        not result["unavailable"]
        and any(source in ipmi_lan_errors for source in result["diagnostics"])
        and any(
            field.startswith("network.")
            and source == "Redfish EthernetInterface"
            for field, source in result["sources"].items()
        )
    )
    for source, error in result["diagnostics"].items():
        if redfish_recovered_lan and source in ipmi_lan_errors:
            continue
        prefix = "Warning: " if not result["unavailable"] else ""
        print(f"{prefix}{source}: {display_text(error)}", file=sys.stderr)
    return 1 if result["unavailable"] else 0


CATEGORIES = (
    "System",
    "Processor",
    "Memory Controller",
    "BaseBoard",
    "Power",
    "Thermal",
    "PCIE Device",
    "PCIE Function",
    "Storage",
)


def relation(resource: Record, name: str) -> Any:
    if name in resource:
        return resource[name]
    return (resource.get("Links") or {}).get(name)


def items(client: Redfish, value: Any) -> List[Record]:
    if value is None:
        raise QueryError("No Redfish link exposed")

    def fetch(row: object) -> Record:
        if not isinstance(row, dict):
            raise QueryError("Unexpected Redfish inventory record")
        if set(row) <= {"@odata.id", "@odata.type", "@odata.etag"}:
            return client.get(link(row))
        return row

    if isinstance(value, list):
        if len(value) > 1024:
            raise QueryError("Redfish inventory exceeds 1024 records")
        return [fetch(row) for row in value]

    path = link(value)
    page = client.get(path)
    if "Members" not in page:
        return [page]
    count = page.get("Members@odata.count")
    result = []
    seen = {path}
    member_ids = set()
    while True:
        members = page.get("Members")
        if not isinstance(members, list) or len(result) + len(members) > 1024:
            raise QueryError("Invalid or oversized Redfish collection")
        for row in members:
            if not isinstance(row, dict):
                raise QueryError("Unexpected Redfish collection member")
            identity = row.get("@odata.id")
            if identity is not None:
                identity = redfish_path(identity)
                if identity in member_ids:
                    raise QueryError("Duplicate Redfish collection member")
                member_ids.add(identity)
            result.append(fetch(row))
        next_path = page.get("Members@odata.nextLink")
        if next_path is None:
            if count is not None and count != len(result):
                raise QueryError("Incomplete Redfish collection")
            return result
        if isinstance(next_path, str) and next_path.startswith("?"):
            next_path = path + next_path
        next_path = redfish_path(next_path, allow_query=True)
        if (
            next_path.partition("?")[0].rstrip("/") != path.rstrip("/")
            or next_path in seen
            or len(seen) >= 32
        ):
            raise QueryError("Unexpected or repeated Redfish next page")
        seen.add(next_path)
        page = client.get(next_path, allow_query=True)


def read_inventory(
    client: Redfish, diagnostics: Dict[str, str], label: str, value: Any
) -> Optional[List[Record]]:
    try:
        return items(client, value)
    except QueryError as exc:
        diagnostics[label] = str(exc)
        return None


def append_inventory(inventory: Record, category: str, row: Record) -> None:
    if inventory[category] is None:
        inventory[category] = []
    inventory[category].append(row)


def attach_inventory(
    inventory: Record,
    category: str,
    parent: str,
    identity: Any,
    data: Optional[List[Record]],
) -> None:
    if data is not None:
        append_inventory(
            inventory, category, {parent: identity, "items": data}
        )


def collect_pcie(
    client: Redfish,
    inventory: Record,
    diagnostics: Dict[str, str],
    parent: str,
    identity: Any,
    resource: Record,
) -> None:
    label = f"{parent.title()} {identity}"
    device_link = relation(resource, "PCIeDevices")
    devices = (
        read_inventory(
            client, diagnostics, f"{label} PCIE Device", device_link
        )
        if device_link is not None
        else None
    )
    attach_inventory(inventory, "PCIE Device", parent, identity, devices)
    direct = relation(resource, "PCIeFunctions")
    if direct is not None:
        data = read_inventory(
            client, diagnostics, f"{label} PCIE Function", direct
        )
        attach_inventory(inventory, "PCIE Function", parent, identity, data)
        if data is not None:
            return
    if devices == []:
        attach_inventory(inventory, "PCIE Function", parent, identity, [])
    for device in devices or []:
        did = device.get("Id") or device.get("@odata.id")
        data = read_inventory(
            client,
            diagnostics,
            f"{label} PCIE Device {did} functions",
            relation(device, "PCIeFunctions"),
        )
        if data is not None:
            append_inventory(
                inventory,
                "PCIE Function",
                {parent: identity, "device": did, "items": data},
            )


def collect_inventory(client: Redfish) -> Record:
    inventory: Record = dict.fromkeys(CATEGORIES)
    diagnostics: Dict[str, str] = {}

    root = client.get("/redfish/v1/")
    systems = read_inventory(
        client, diagnostics, "Systems", root.get("Systems")
    )
    inventory["System"] = systems
    for system in systems or []:
        sid = system.get("Id") or system.get("@odata.id")
        for category, key in (
            ("Processor", "Processors"),
            ("Memory Controller", "Memory"),
        ):
            data = read_inventory(
                client,
                diagnostics,
                f"System {sid} {category}",
                relation(system, key),
            )
            attach_inventory(inventory, category, "system", sid, data)

        collect_pcie(client, inventory, diagnostics, "system", sid, system)

        storage = read_inventory(
            client,
            diagnostics,
            f"System {sid} Storage",
            relation(system, "Storage"),
        )
        if storage == []:
            attach_inventory(inventory, "Storage", "system", sid, storage)
        for entry in storage or []:
            eid = entry.get("Id") or entry.get("@odata.id")
            drives = relation(entry, "Drives")
            controllers = relation(entry, "Controllers")
            if controllers is None:
                controllers = entry.get("StorageControllers")
            append_inventory(
                inventory,
                "Storage",
                {
                    "system": sid,
                    "storage": entry,
                    "drives": (
                        read_inventory(
                            client,
                            diagnostics,
                            f"Storage {eid} drives",
                            drives,
                        )
                        if drives is not None
                        else None
                    ),
                    "controllers": (
                        read_inventory(
                            client,
                            diagnostics,
                            f"Storage {eid} controllers",
                            controllers,
                        )
                        if controllers is not None
                        else None
                    ),
                },
            )

    managers = read_inventory(
        client, diagnostics, "Managers", root.get("Managers")
    )
    for manager in managers or []:
        mid = manager.get("Id") or manager.get("@odata.id")
        append_inventory(
            inventory,
            "BaseBoard",
            {
                "bmc": manager,
                "network_interfaces": read_inventory(
                    client,
                    diagnostics,
                    f"Manager {mid} network interfaces",
                    relation(manager, "EthernetInterfaces"),
                ),
            },
        )

    chassis = read_inventory(
        client, diagnostics, "Chassis", root.get("Chassis")
    )
    chassis_pcie_fallback = (
        inventory["PCIE Device"] is None or inventory["PCIE Function"] is None
    )
    for enclosure in chassis or []:
        cid = enclosure.get("Id") or enclosure.get("@odata.id")
        if chassis_pcie_fallback:
            collect_pcie(
                client, inventory, diagnostics, "chassis", cid, enclosure
            )
        for category, modern, parts in (
            (
                "Power",
                "PowerSubsystem",
                ("PowerSupplies", "PowerDistribution"),
            ),
            ("Thermal", "ThermalSubsystem", ("Fans", "ThermalMetrics")),
        ):
            modern_link = relation(enclosure, modern)
            legacy_link = relation(enclosure, category)
            if legacy_link is None and modern_link is None:
                diagnostics[f"Chassis {cid} {category}"] = (
                    "No Redfish link exposed"
                )
            if legacy_link is not None:
                attach_inventory(
                    inventory,
                    category,
                    "chassis",
                    cid,
                    read_inventory(
                        client,
                        diagnostics,
                        f"Chassis {cid} {category}",
                        legacy_link,
                    ),
                )
            if modern_link is not None:
                data = read_inventory(
                    client,
                    diagnostics,
                    f"Chassis {cid} {modern}",
                    modern_link,
                )
                if data is not None:
                    for entry in data:
                        section = {"chassis": cid, "subsystem": entry}
                        for part in parts:
                            linked = relation(entry, part)
                            if linked is not None:
                                section[part] = read_inventory(
                                    client,
                                    diagnostics,
                                    f"Chassis {cid} {part}",
                                    linked,
                                )
                        append_inventory(inventory, category, section)
        sensors = relation(enclosure, "Sensors")
        if sensors is not None:
            readings = read_inventory(
                client, diagnostics, f"Chassis {cid} sensors", sensors
            )
            if readings is not None:
                thermal = [
                    r
                    for r in readings
                    if r.get("ReadingType") in {"Temperature", "Rotational"}
                ]
                power = [
                    r
                    for r in readings
                    if r.get("ReadingType")
                    in {"Power", "Voltage", "Current", "Energy"}
                ]
                if thermal:
                    append_inventory(
                        inventory,
                        "Thermal",
                        {"chassis": cid, "sensors": thermal},
                    )
                if power:
                    append_inventory(
                        inventory, "Power", {"chassis": cid, "sensors": power}
                    )
    return {
        "target": client.target,
        "source": "Redfish",
        "inventory": inventory,
        "diagnostics": diagnostics,
        "unavailable": [
            category for category, value in inventory.items() if value is None
        ],
    }


def parse_inventory_args(
    argv: Optional[Sequence[str]], prog: Optional[str]
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Display BMC System Inventory using read-only Redfish " "queries."
        ),
    )
    trust = parser.add_mutually_exclusive_group()
    trust.add_argument("--ca-file", help="Trusted CA certificate PEM")
    trust.add_argument(
        "--certificate-sha256",
        help="Independently verified fingerprint (hex or OpenSSL output line)",
    )
    parser.add_argument("--tls-name", help="DNS name on the BMC certificate")
    parser.add_argument(
        "--json", action="store_true", help="Print structured Redfish data"
    )
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read password from stdin (launcher input may be echoed)",
    )
    auth.add_argument(
        "--saved-credentials",
        action="store_true",
        help="Use credentials saved by the Checkbox BMC credentials job",
    )
    args = parser.parse_args(argv)
    if args.saved_credentials and (args.ca_file or args.certificate_sha256):
        parser.error("TLS trust options cannot be used with saved credentials")
    return args


def inventory_main(
    argv: Optional[Sequence[str]] = None, *, prog: Optional[str] = None
) -> int:
    args = parse_inventory_args(argv, prog)
    try:
        with ExitStack() as cleanup:
            if args.saved_credentials:
                cleanup.callback(clear_credentials)
            if not shutil.which("curl"):
                raise QueryError("curl not on PATH")
            if args.tls_name:
                validate_tls_name(args.tls_name)
            credentials = (
                load_credentials() if args.saved_credentials else None
            )
            if credentials is not None:
                target = credentials[0]
            else:
                print("BMC IP:", file=sys.stderr, flush=True)
                target = str(ipaddress.ip_address(input().strip()))
                if "%" in target:
                    raise ValueError(
                        "use a routable IP without a scope identifier"
                    )
            ca_file = args.ca_file
            if credentials is not None:
                ca_file = certificate_file(
                    cleanup, target, args.tls_name, credentials[3]
                )
            elif args.certificate_sha256:
                ca_file = certificate_file(
                    cleanup, target, args.tls_name, args.certificate_sha256
                )
            if credentials is None:
                print("Username:", file=sys.stderr, flush=True)
                user = input().strip()
                password = read_password(args.password_stdin)
            else:
                user, password = credentials[1:3]
            if not user or not password:
                raise ValueError("username and password must not be empty")
            client = Redfish(target, user, password, ca_file, args.tls_name)
            result: Dict[str, Any] = collect_inventory(client)
    except (
        ValueError,
        EOFError,
        getpass.GetPassWarning,
        OSError,
        QueryError,
    ) as exc:
        print(f"Cannot collect BMC inventory: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(render_inventory(result["inventory"]))
    for section, error in result["diagnostics"].items():
        if error != "No Redfish link exposed":
            print(f"{section}: {error}", file=sys.stderr)
    return 1 if result["unavailable"] or result["diagnostics"] else 0


TABLES: Dict[str, List[str]] = {
    name: list(map(str, columns))
    for name, columns in {
        "System Info": (
            "Name Description Model IndicatorLED Manufacturer PowerState "
            "SerialNumber PartNumber SystemType AssetTag BiosVersion UUID "
            "State"
        ).split(),
        "Processor Info": (
            "Id Name Manufacturer MaxSpeedMHz Model ProcessorArchitecture "
            "ProcessorType Socket EffectiveFamily TotalCores State"
        ).split(),
        "Memory Controller Info": [
            "Id",
            "Name",
            "Capacity MiB",
            "Manufacturer",
            "Serial Number",
            "Part Number",
            "State",
            "OperatingSpeed Mhz",
            "Memory Type",
            "Description",
            "AllowedSpeed MHz",
            "Device Locator",
        ],
        "Baseboard Info": [
            "Name",
            "Description",
            "FirmwareVersion",
            "Model",
            "State",
            "PowerState",
        ],
        "Network Interfaces Info": (
            "Name MACAddress InterfaceEnabled IPv4Addresses HostName "
            "FullDuplex "
            "PermanentMACAddress WWPN State"
        ).split(),
        "Voltage Info": [
            "Name",
            "MemberId",
            "State",
            "MinReadingRange",
            "MaxReadingRange",
        ],
        "Fan Info": (
            "Name MemberId PhysicalContext State Reading(RPM) "
            "MinReadingRange MaxReadingRange"
        ).split(),
        "Temperature Info": (
            "Name MemberId PhysicalContext State Reading(Celsius)"
        ).split(),
        "PCIE Device Info": (
            "Name Description Manufacturer AssetTag DeviceType "
            "FirmwareVersion State"
        ).split(),
        "PCIE Function Info": [
            "Id",
            "Name",
            "Device Linked",
            "Device Class",
            "Class Code",
            "Device Id",
            "Vendor Id",
            "Function Id",
            "Revision Id",
            "Sub System Id",
            "Sub System Vendor Id",
            "State",
        ],
        "Storage Drive Info": (
            "Name SerialNumber Manufacturer Location Protocol Model Revision "
            "EncryptionStatus MediaType State"
        ).split(),
        "Storage Controller Info": (
            "MemberId SerialNumber Model FirmwareVersion SpeedGbps State"
        ).split(),
    }.items()
}

INVENTORY_THRESHOLDS = {
    "UNR": "UpperNonRecoverable",
    "UC": "UpperCritical",
    "UNC": "UpperNonCritical",
    "LNC": "LowerNonCritical",
    "LC": "LowerCritical",
    "LNR": "LowerNonRecoverable",
}

for table in ("Voltage Info", "Fan Info", "Temperature Info"):
    TABLES[table].extend(INVENTORY_THRESHOLDS)

# Redfish properties (and related schemas) are defined at
# https://redfish.dmtf.org/schemas/v1/ComputerSystem.v1_0_0.json
# https://redfish.dmtf.org/schemas/v1/PCIeFunction.v1_0_0.json
# https://redfish.dmtf.org/schemas/v1/Sensor.v1_0_0.json
# Display labels come from the BMC inventory test plan; aliases map those
# labels to schema properties and older firmware/vendor spellings.
ALIASES = {
    "State": ("Status.State",),
    "HostName": ("Hostname",),
    "Capacity MiB": ("CapacityMiB",),
    "Serial Number": ("SerialNumber",),
    "Part Number": ("PartNumber",),
    "OperatingSpeed Mhz": ("OperatingSpeedMhz", "OperatingSpeedMHz"),
    "Memory Type": ("MemoryDeviceType", "MemoryType"),
    "AllowedSpeed MHz": ("AllowedSpeedsMHz",),
    "Device Locator": ("DeviceLocator",),
    "Device Linked": ("Links.PCIeDevice.Id",),
    "Device Class": ("DeviceClass",),
    "Class Code": ("ClassCode",),
    "Device Id": ("DeviceId",),
    "Vendor Id": ("VendorId",),
    "Function Id": ("FunctionId",),
    "Revision Id": ("RevisionId",),
    "Sub System Id": ("SubsystemId", "SubSystemId"),
    "Sub System Vendor Id": ("SubsystemVendorId", "SubSystemVendorId"),
    "Location": ("PhysicalLocation.PartLocation.ServiceLabel",),
    "Reading(RPM)": ("ReadingRPM", "SpeedRPM.Reading"),
    "Reading(Celsius)": ("ReadingCelsius",),
    **{
        short: (full, f"Thresholds.{full}.Reading")
        for short, full in INVENTORY_THRESHOLDS.items()
    },
}


def get_path(record: object, path: str) -> Any:
    for key in path.split("."):
        if not isinstance(record, dict):
            return None
        record = record.get(key)
    return record


def rows(value: object) -> List[Record]:
    return (
        [row for row in value if isinstance(row, dict)]
        if isinstance(value, list)
        else []
    )


def text(value: object) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (str, int, float)):
        return "".join(
            char if char.isprintable() else " " for char in str(value)
        ).strip()
    if isinstance(value, list):
        return ", ".join(filter(None, (text(item) for item in value)))
    return ""


def field_value(record: Record, label: str) -> str:
    if label == "IPv4Addresses" and isinstance(record.get(label), list):
        return text([row.get("Address") for row in rows(record[label])])
    for path in (label, *ALIASES.get(label, ())):
        value = text(get_path(record, path))
        if value:
            return value
    return ""


def flatten(groups: object, key: str = "items") -> List[Record]:
    return [item for group in rows(groups) for item in rows(group.get(key))]


def readings(
    groups: object,
    legacy_key: str,
    modern_type: str,
    unit: Optional[str] = None,
    display_key: Optional[str] = None,
) -> List[Record]:
    legacy = [
        (group.get("chassis"), row)
        for group in rows(groups)
        for record in rows(group.get("items"))
        for row in rows(record.get(legacy_key))
    ]
    covered = {chassis for chassis, _ in legacy}
    modern = []
    for group in rows(groups):
        if group.get("chassis") in covered:
            continue
        for row in rows(group.get("sensors")):
            if row.get("ReadingType") != modern_type:
                continue
            result = dict(row)
            if display_key and row.get("ReadingUnits") == unit:
                result[display_key] = row.get("Reading")
            modern.append(result)
    return [row for _, row in legacy] + modern


def render_inventory(inventory: Record) -> str:
    baseboard = rows(inventory.get("BaseBoard"))
    power = inventory.get("Power")
    thermal = inventory.get("Thermal")
    panels = [
        ("System", [("System Info", rows(inventory.get("System")))]),
        (
            "Processor",
            [("Processor Info", flatten(inventory.get("Processor")))],
        ),
        (
            "Memory Controller",
            [
                (
                    "Memory Controller Info",
                    flatten(inventory.get("Memory Controller")),
                )
            ],
        ),
        (
            "BaseBoard",
            [
                (
                    "Baseboard Info",
                    [
                        entry["bmc"]
                        for entry in baseboard
                        if isinstance(entry.get("bmc"), dict)
                    ],
                ),
                (
                    "Network Interfaces Info",
                    flatten(baseboard, "network_interfaces"),
                ),
            ],
        ),
        ("Power", [("Voltage Info", readings(power, "Voltages", "Voltage"))]),
        (
            "Thermal",
            [
                (
                    "Fan Info",
                    readings(
                        thermal, "Fans", "Rotational", "RPM", "Reading(RPM)"
                    )
                    or flatten(thermal, "Fans"),
                ),
                (
                    "Temperature Info",
                    readings(
                        thermal,
                        "Temperatures",
                        "Temperature",
                        "Cel",
                        "Reading(Celsius)",
                    ),
                ),
            ],
        ),
        (
            "PCIE Device",
            [("PCIE Device Info", flatten(inventory.get("PCIE Device")))],
        ),
        (
            "PCIE Function",
            [("PCIE Function Info", flatten(inventory.get("PCIE Function")))],
        ),
        (
            "Storage",
            [
                (
                    "Storage Drive Info",
                    flatten(inventory.get("Storage"), "drives"),
                ),
                (
                    "Storage Controller Info",
                    flatten(inventory.get("Storage"), "controllers"),
                ),
            ],
        ),
    ]
    lines = ["System Inventory"]
    for category, tables in panels:
        lines.extend(("", f"[{category}]"))
        for title, records in tables:
            lines.append(f"  {title}")
            shown = []
            for record in records:
                values = []
                for label in TABLES[title]:
                    value = field_value(record, label)
                    if value:
                        values.append((label, value))
                if values:
                    shown.append(values)
            if not shown:
                lines.append("    Information Not Available")
                continue
            width = max(len(label) for values in shown for label, _ in values)
            for index, values in enumerate(shown):
                if index:
                    lines.append("")
                for label, value in values:
                    lines.append(f"    {(label + ':'):<{width + 1}} {value}")
    return "\n".join(lines)


SENSOR_THRESHOLDS = {
    "lower_non_recoverable": ("lower nr",),
    "lower_critical": ("lower c",),
    "lower_non_critical": ("lower nc",),
    "upper_non_critical": ("upper nc",),
    "upper_critical": ("upper c",),
    "upper_non_recoverable": ("upper nr",),
}


def parse_sensor_details(text: str) -> List[Record]:
    parsed: List[Record] = csv_rows(
        text,
        {
            "name": ("name", "sensor name"),
            "type": ("type", "sensor type", "sensor group"),
            "state": ("state", "sensor state"),
            "reading": ("reading", "sensor reading"),
            "unit": ("units", "unit"),
            "event": ("event", "events", "sensor event"),
            **SENSOR_THRESHOLDS,
        },
    )
    if not parsed or any(row["name"] is None for row in parsed):
        raise QueryError("No complete sensor list was returned")
    for row in parsed:
        row["thresholds"] = {name: row.pop(name) for name in SENSOR_THRESHOLDS}
    return parsed


def parse_sensor_args(
    argv: Optional[Sequence[str]], prog: Optional[str]
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Show BMC sensor names, types and readings " "using FreeIPMI."
        ),
    )
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read password from stdin (launcher input may be echoed)",
    )
    auth.add_argument(
        "--saved-credentials",
        action="store_true",
        help="Use credentials saved by the Checkbox BMC credentials job",
    )
    return parser.parse_args(argv)


def sensor_main(
    argv: Optional[Sequence[str]] = None, *, prog: Optional[str] = None
) -> int:
    args = parse_sensor_args(argv, prog)
    try:
        if not shutil.which("ipmi-sensors"):
            raise QueryError(
                "ipmi-sensors not on PATH; on Ubuntu run "
                "'sudo apt install freeipmi-tools'"
            )
        if args.saved_credentials:
            target, user, password, _fingerprint = load_credentials()
        else:
            print("BMC IP:", file=sys.stderr, flush=True)
            target = str(ipaddress.ip_address(input().strip()))
            if "%" in target:
                raise ValueError(
                    "use a routable IP without a scope identifier"
                )
            print("Username:", file=sys.stderr, flush=True)
            user = input().strip()
            password = read_password(args.password_stdin)
        with freeipmi_session(target, user, password) as ipmi:
            sensors = parse_sensor_details(
                ipmi.sensor_output("--output-sensor-thresholds")
            )
    except (
        ValueError,
        EOFError,
        getpass.GetPassWarning,
        OSError,
        QueryError,
    ) as exc:
        print(f"Cannot collect BMC sensors: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    result = [
        {field: sensor[field] for field in ("name", "type", "reading")}
        for sensor in sensors
    ]
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


COMMANDS = {
    "credentials": credentials_main,
    "dashboard": dashboard_main,
    "inventory": inventory_main,
    "sensor": sensor_main,
}


def parse_command_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="bmc_cli.py",
        description=__doc__,
        epilog="Run bmc_cli.py COMMAND --help for command-specific options.",
    )
    subparsers = parser.add_subparsers(dest="command")
    for name, handler in COMMANDS.items():
        subparsers.add_parser(name, add_help=False).set_defaults(
            handler=handler
        )
    args = parser.parse_args(argv[:1])
    if args.command is None:
        parser.error("a command is required")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    args = parse_command_args(argv)
    return args.handler(argv[1:], prog=f"bmc_cli.py {args.command}")


if __name__ == "__main__":
    sys.exit(main())
