#!/usr/bin/env python3
import argparse
import errno
import hashlib
import logging
import os
import shlex
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

SYS_THERMAL_PATH = Path("/sys/class/thermal")


def init_logger():
    """
    Set the logger to log DEBUG and INFO to stdout, and
    WARNING, ERROR, CRITICAL to stderr.
    """
    root_logger = logging.getLogger(__name__)
    root_logger.setLevel(logging.INFO)
    logger_format = "%(asctime)s %(levelname)-8s %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    # Log DEBUG and INFO to stdout, others to stderr
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(logging.Formatter(logger_format, date_format))

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(logging.Formatter(logger_format, date_format))

    stdout_handler.setLevel(logging.DEBUG)
    stderr_handler.setLevel(logging.WARNING)

    # Add a filter to the stdout handler to limit log records to
    # INFO level and below
    stdout_handler.addFilter(lambda record: record.levelno <= logging.INFO)

    root_logger.addHandler(stderr_handler)
    root_logger.addHandler(stdout_handler)

    return root_logger


logger = init_logger()


class SnapshotEntry(NamedTuple):
    name: str
    type: str
    stable_source: str


class ThermalMonitor:

    def __init__(self, name: str):
        self._name = name
        self.root_node = SYS_THERMAL_PATH.joinpath(self._name)
        self.type_node = self.root_node.joinpath("type")
        self.temp_node = self.root_node.joinpath("temp")
        self.mode_node = self.root_node.joinpath("mode")
        self.initial_temp = None

    def _read_node(self, node: Path):
        if node.exists():
            try:
                return node.read_text().strip("\n")
            except OSError as e:
                if e.errno == errno.ENODATA and node == self.temp_node:
                    raise SystemExit(
                        f"Error: The {self._name}-{self.type} "
                        "temperature is not available "
                        "(ENODATA): the sensor's power domain is off. Check "
                        "that its driver is running; if the domain is "
                        "power-gated while idle, list the device that "
                        "powers it in TZ_KEEP_POWERED. A zone that can "
                        "never be powered can be skipped with "
                        "TZ_ALLOW_NO_DATA."
                    )
                raise SystemExit(f"Failed to read node: {node!s}\n{e}")
        else:
            raise FileNotFoundError(f"{node!s} file not exists")

    @property
    def name(self):
        return self._name

    @property
    def type(self):
        return self._read_node(self.type_node)

    @property
    def temperature(self):
        temp = self._read_node(self.temp_node)
        if not temp.isnumeric():
            raise ValueError("temperate value is not a number!")
        # safe to cast to int here,
        # since .isnumeric rejects all non-numerical chars
        # which means all chars in temp must be 0,1,...9
        # then it must be an int
        return int(temp)

    @property
    def temperature_available(self):
        """False when the zone reports no data (ENODATA).

        Some sensors (e.g. Jetson gpu/cv zones) return ENODATA while their
        power domain is off; there is no temperature to monitor then.
        """
        try:
            self.temp_node.read_text()
        except OSError as e:
            if e.errno == errno.ENODATA:
                return False
            raise
        return True

    @property
    def mode(self):
        return self._read_node(self.mode_node)

    def _read_optional_node(self, node: Path):
        if node.exists():
            return self._read_node(node)
        return ""

    def _resolve_optional_node_path(self, node: Path):
        if node.exists():
            return str(node.resolve(strict=False))
        return ""

    @property
    def sysfs_path(self):
        return str(self.root_node.resolve(strict=False))

    @property
    def device_path(self):
        return self._resolve_optional_node_path(
            self.root_node.joinpath("device")
        )

    @property
    def of_node_path(self):
        return self._resolve_optional_node_path(
            self.root_node.joinpath("device", "of_node")
        )

    @property
    def firmware_node_path(self):
        return self._read_optional_node(
            self.root_node.joinpath("device", "firmware_node", "path")
        )

    @property
    def cdev_types(self) -> "Sequence[str]":
        """Sorted tuple of cooling device types bound to this zone.

        Cooling devices are discovered via cdev* symlinks.

        cdev* entries are part of the official thermal sysfs ABI and
        are present whenever a cooling device is associated with the
        zone. They are reported for diagnostics only: bindings change at
        runtime (e.g. a GPU devfreq or CPU-cluster cpufreq cooling device
        appears or disappears with its driver), so they are not part of
        stable_source.
        """
        types: "list[str]" = []
        for entry in sorted(self.root_node.glob("cdev[0-9]*")):
            # Only match cdevN, not cdevN_trip_point and similar files.
            if not entry.name[4:].isdigit():
                continue
            t = self._read_optional_node(entry.joinpath("type"))
            if t:
                types.append(t)
        return tuple(sorted(types))

    @property
    def stable_source(self) -> str:
        return (
            self.of_node_path
            or self.firmware_node_path
            or self.device_path
            or self.type
        )

    @property
    def stable_id(self):
        stable_data = f"{self.type}|{self.stable_source}"
        return hashlib.sha1(stable_data.encode()).hexdigest()[:12]


def list_thermal_zones() -> "list[ThermalMonitor]":
    """List of all thermal zones sorted by the basename"""
    zones = sorted(SYS_THERMAL_PATH.glob("thermal_zone*"))
    return [ThermalMonitor(zone.name) for zone in zones]


def group_thermal_zones() -> "defaultdict[str, list[ThermalMonitor]]":
    """Group thermal zones by their stable_id

    This is added specifically to handle intel NVL, see issue 3167 on github
    Basically 2 cpu dies both expose x86_pkg_temp
    with no way to tell them apart

    So we just treat them as one single unit here
    A group passes the test if all nodes in the same group passes
    """
    groups: "defaultdict[str, list[ThermalMonitor]]" = defaultdict(list)
    for node in list_thermal_zones():
        groups[node.stable_id].append(node)
    return groups


def _load_snapshot(snapshot_path: Path) -> "dict[str, SnapshotEntry]":
    """Load a temperature snapshot

    :param snapshot_path: where the snapshots are
    :return: key is stable_id, value is the snapshot object
    """
    entries: "dict[str, SnapshotEntry]" = {}
    for line in snapshot_path.read_text().splitlines():
        if not line:
            continue
        stable_id, name, zone_type, stable_source = line.split("\t", 3)
        entries[stable_id] = SnapshotEntry(name, zone_type, stable_source)
    return entries


def _reconcile_legacy_id_upgrades(
    before_entries: "dict[str, SnapshotEntry]",
    after_entries: "dict[str, SnapshotEntry]",
    missing_ids: "Sequence[str]",
    new_ids: "Sequence[str]",
):
    """Best-effort mapping for stable_id algorithm upgrades.

    This is intended for snapshots produced before/after stable_id strategy
    changes where the thermal zone identity did not actually change.
    """
    after_by_name_type: "defaultdict[tuple[str, str], list[str]]" = (
        defaultdict(list)
    )
    for stable_id in new_ids:
        entry = after_entries[stable_id]
        key = (entry.name, entry.type)
        after_by_name_type[key].append(stable_id)

    upgraded: "list[tuple[str, str, SnapshotEntry, SnapshotEntry]]" = []
    missing_remaining: "list[str]" = []
    new_remaining = set(new_ids)

    for stable_id in missing_ids:
        before = before_entries[stable_id]
        key = (before.name, before.type)
        matches = after_by_name_type.get(key, [])
        if len(matches) != 1:
            missing_remaining.append(stable_id)
            continue

        upgraded_id = matches[0]
        if upgraded_id not in new_remaining:
            missing_remaining.append(stable_id)
            continue

        upgraded.append(
            (stable_id, upgraded_id, before, after_entries[upgraded_id])
        )
        new_remaining.remove(upgraded_id)

    return upgraded, sorted(missing_remaining), sorted(new_remaining)


def resolve_thermal_zone_names(
    stable_id: str, zone_type: "str | None" = None
) -> "list[str]":
    nodes = group_thermal_zones()[stable_id]
    return [
        node.name
        for node in nodes
        if zone_type is None or node.type == zone_type
    ]


def check_temperature(current: int, initial: int):
    logger.info("Initial value: %s, current value: %s", initial, current)
    return current != 0 and current != initial


def _zone_type_listed(env_name: str, zone_type: str):
    """True when env_name is "all" or a |-separated list containing type."""
    value = os.getenv(env_name, "").strip()
    if not value:
        return False

    if value.lower() == "all":
        return True

    listed_types = {entry.strip() for entry in value.split("|")}
    return zone_type in listed_types


def ignore_temp_check_enabled(zone_type: str):
    return _zone_type_listed("TZ_IGNORE_TEMP_CHECK", zone_type)


KEEP_POWERED_TIMEOUT = 20


def _keep_powered_devices(zone_type: str) -> "list[str]":
    """Devices listed for zone_type in TZ_KEEP_POWERED.

    Format: "<type>:<dev>[,<dev>]|<type>:<dev>...", device paths may
    contain ":" (e.g. PCI 0000:01:00.0), so only the first ":" splits.
    """
    for entry in os.getenv("TZ_KEEP_POWERED", "").split("|"):
        name, _, devices = entry.strip().partition(":")
        if name.strip() == zone_type:
            return [d.strip() for d in devices.split(",") if d.strip()]
    return []


def _no_data_allowed(zone_type: str) -> bool:
    """True when a zone of zone_type may be skipped for having no data.

    Zones in TZ_KEEP_POWERED are powered for the test, so no data while
    idle does not make them skippable.
    """
    return _zone_type_listed(
        "TZ_ALLOW_NO_DATA", zone_type
    ) and not _keep_powered_devices(zone_type)


def _write_power_control(control: Path, value: str):
    """Write power/control in a child process.

    Setting "on" runs the driver's runtime resume; if that hangs, the
    test fails after KEEP_POWERED_TIMEOUT instead of blocking the whole
    session. The child gets no inherited stdout/stderr: checkbox waits
    for EOF on the job's pipes, which a child stuck in D state would
    keep open.
    """
    proc = subprocess.Popen(
        ["sh", "-c", 'echo "$1" > "$2"', "sh", value, str(control)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        rc = proc.wait(timeout=KEEP_POWERED_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SystemExit(
            f"Error: {control} did not respond within "
            + f"{KEEP_POWERED_TIMEOUT} s after writing {value} "
            + "(driver runtime resume failed?)"
        )
    if rc != 0:
        # make type checker happy, stderr=subprocess.PIPE guarantees non-null
        assert proc.stderr
        raise SystemExit(
            f"Error: failed to set {control} to {value}: "
            + proc.stderr.read().decode().strip()
        )


def _restore_power(restore: "list[tuple[Path, str]]"):
    """Restore every device; collect the errors instead of stopping."""
    errors: "list[str]" = []
    for control, original in reversed(restore):
        logger.info("# Restore %s to %s", control, original)
        try:
            _write_power_control(control, original)
        except SystemExit as e:
            errors.append(str(e))
    return errors


@contextmanager
def keep_powered(zone_type: str):
    """Keep the TZ_KEEP_POWERED devices of zone_type powered on.

    A device whose power/control is already "on" is left untouched;
    otherwise it is set to "on" and restored to its original value
    afterwards, also when the test or the power-on itself fails. A
    restore error fails the test, but never hides an earlier error.
    """
    restore: "list[tuple[Path, str]]" = []
    try:
        for device in _keep_powered_devices(zone_type):
            control = Path(device, "power", "control")
            if not control.exists():
                raise SystemExit(
                    f"Error: TZ_KEEP_POWERED device {device} has no "
                    "power/control"
                )
            original = control.read_text().strip()
            if original == "on":
                logger.info("# %s is already powered on", device)
                continue
            logger.info("# Power on %s (was %s)", device, original)
            # queued before the write: a failed driver resume can still
            # leave power/control set to "on"
            restore.append((control, original))
            _write_power_control(control, "on")
        yield
    except BaseException:
        for error in _restore_power(restore):
            logger.error(error)
        raise
    errors = _restore_power(restore)
    if errors:
        raise SystemExit("\n".join(errors))


def check_temperature_readable(target_name: str, thermal_op: ThermalMonitor):
    current_value = thermal_op.temperature
    logger.info(
        "# TZ_IGNORE_TEMP_CHECK matches %s, readable temperature is %s",
        thermal_op.type,
        current_value,
    )
    logger.info(
        "# Temperature readability check for %s (%s) thermal passed",
        target_name,
        thermal_op.type,
    )


def monitor_temperature_change(
    target_name: str, thermal_op: ThermalMonitor, duration: int, cmd: str
):
    initial_value = thermal_op.temperature

    result = False
    proc = None
    try:
        proc = subprocess.Popen(shlex.split(cmd))
    except Exception:
        # Bypass any error while issue command through Popen
        # Due to the command here is trying to increase system loading
        logger.exception(f"{cmd} failed")

    for _ in range(duration):
        cur_temp = thermal_op.temperature
        result = check_temperature(cur_temp, initial_value)
        if result:
            logger.info(
                "# The temperature of %s (%s) thermal has been altered",
                target_name,
                thermal_op.type,
            )
            break
        time.sleep(1)
    if proc and proc.poll() is None:
        # kill the subprocess if it is still alive
        proc.kill()

    if result is False:
        logger.error(
            "# The temperature of the %s (%s) thermal remains "
            "consistently at %s",
            target_name,
            thermal_op.type,
            initial_value,
        )
        raise SystemExit(1)


def _drop_allowed_no_data_zones(zone_names: "list[str]") -> "list[str]":
    """Leave out zones that allowed to have no data

    If no zone is left, all zones are kept so the test fails on the missing
    data instead of passing without testing anything.
    """
    if not os.getenv("TZ_ALLOW_NO_DATA", "").strip():
        return zone_names
    zones_kept: "list[str]" = []
    for name in zone_names:
        node = ThermalMonitor(name)
        if _no_data_allowed(node.type) and not node.temperature_available:
            logger.info(
                "# Skip %s (%s): no data, allowed by TZ_ALLOW_NO_DATA",
                name,
                node.type,
            )
            continue
        zones_kept.append(name)
    return zones_kept or zone_names


def thermal_monitor_test(args: argparse.Namespace):
    if args.name is not None:
        names = [args.name]
    else:
        names = resolve_thermal_zone_names(
            args.stable_id, zone_type=args.zone_type
        )
        if not names:
            raise SystemExit(
                "Error: Unable to resolve thermal zone for "
                f"stable_id={args.stable_id}"
            )
        # a zone that vanished since discovery (e.g. after resume) must
        # not let the group pass on the zones that are left
        if args.zone_count is not None and len(names) != args.zone_count:
            raise SystemExit(
                f"Error: expected {args.zone_count} zones for "
                f"stable_id={args.stable_id}, found {len(names)}: "
                f"{' '.join(names)}"
            )

    if args.extra_commands == "stress-ng":
        cmd = (
            "stress-ng --cpu 0 --io 4 --vm 2 --vm-bytes 128M "
            + f"--timeout {args.duration}s"
        )
    else:
        cmd = args.extra_commands

    names = _drop_allowed_no_data_zones(names)
    if len(names) == 1:
        monitor_zone(names[0], args.duration, cmd)
        return

    # zones that cannot be told apart are one unit: every one must pass
    failed: "list[str]" = []
    for name in names:
        try:
            monitor_zone(name, args.duration, cmd)
        except SystemExit as e:
            if isinstance(e.code, str):
                logger.error(e.code)
            failed.append(name)
    if failed:
        raise SystemExit(
            f"Error: {len(failed)} of {len(names)} zones of "
            f"stable_id={args.stable_id} failed: {' '.join(failed)}"
        )


def monitor_zone(target_name: str, duration: int, cmd: str):
    thermal_op = ThermalMonitor(target_name)
    zone_type = thermal_op.type
    ignore_temp_check = ignore_temp_check_enabled(zone_type)
    logger.info(
        "# Monitor the temperature of %s (%s) thermal around %s seconds",
        target_name,
        thermal_op.type,
        duration,
    )
    if thermal_op.mode == "disabled":
        raise SystemExit(
            f"Error: The {thermal_op.name}-{thermal_op.type} "
            + "thermal is disabled"
        )

    with keep_powered(zone_type):
        if ignore_temp_check:
            check_temperature_readable(target_name, thermal_op)
            return

        monitor_temperature_change(
            target_name,
            thermal_op,
            duration,
            cmd,
        )


def dump_thermal_zones(args: argparse.Namespace):
    for stable_id, nodes in group_thermal_zones().items():
        first = nodes[0]  # first member of the group
        node_available = [node.temperature_available for node in nodes]
        available = all(node_available)
        # TZ_SKIP always skips; TZ_ALLOW_NO_DATA only skips a group when
        # none of its zones has data, readable zones are still tested
        skip = _zone_type_listed("TZ_SKIP", first.type) or (
            not any(node_available) and _no_data_allowed(first.type)
        )

        # these are used in the resource job
        print(f"type: {first.type}")
        print(f"stable_id: {stable_id}")
        print(f'testable_stable_id: {"none" if skip else stable_id}')
        print(f"zone_count: {len(nodes)}")

        # WARNING: fields with .join probably shouldn't be interpolated in
        # a templated job
        # - they were here before the migration to group-based stable id
        # - assume info only
        print(f'name: {" ".join(node.name for node in nodes)}')
        print(f'mode: {" ".join(node.mode for node in nodes)}')
        print(f'sysfs_path: {" ".join(node.sysfs_path for node in nodes)}')
        print(f"device_path: {first.device_path}")
        print(f"of_node_path: {first.of_node_path}")
        print(f"firmware_node_path: {first.firmware_node_path}")
        print(
            "cdev_types:",
            " ".join("|".join(node.cdev_types) for node in nodes),
        )
        print(f"temp_available: {available}")
        print()


def snapshot_thermal_zones(args: argparse.Namespace):
    rows: "list[str]" = []
    for stable_id, nodes in group_thermal_zones().items():
        names = " ".join(node.name for node in nodes)
        first = nodes[0]
        rows.append(
            f"{stable_id}\t{names}\t{first.type}\t{first.stable_source}"
        )

    snapshot = "\n".join(rows) + "\n"
    if args.output is None:
        print(snapshot, end="")
    else:
        args.output.write_text(snapshot)


def compare_thermal_snapshots(args: argparse.Namespace):
    before_entries = _load_snapshot(args.before)
    after_entries = _load_snapshot(args.after)

    before_ids = set(before_entries)
    after_ids = set(after_entries)
    common_ids = sorted(before_ids & after_ids)
    missing_ids = sorted(before_ids - after_ids)
    new_ids = sorted(after_ids - before_ids)

    stable_id_upgraded = []
    if args.allow_legacy_id_upgrade:
        stable_id_upgraded, missing_ids, new_ids = (
            _reconcile_legacy_id_upgrades(
                before_entries,
                after_entries,
                missing_ids,
                new_ids,
            )
        )

    renumbered: "list[tuple[str, SnapshotEntry, SnapshotEntry]]" = []
    identity_changed: "list[tuple[str, SnapshotEntry, SnapshotEntry]]" = []
    for stable_id in common_ids:
        before = before_entries[stable_id]
        after = after_entries[stable_id]
        if before.name != after.name:
            renumbered.append((stable_id, before, after))
        if (
            before.type != after.type
            or before.stable_source != after.stable_source
        ):
            identity_changed.append((stable_id, before, after))

    print(
        f"summary: before={len(before_ids)}",
        f"after={len(after_ids)}",
        f"missing={len(missing_ids)}",
        f"new={len(new_ids)}",
        f"stable_id_upgraded={len(stable_id_upgraded)}",
        f"identity_changed={len(identity_changed)}",
        f"renumbered={len(renumbered)}",
    )

    for old_id, new_id, before, after in stable_id_upgraded:
        print(
            "stable_id_upgraded:",
            f"type={before.type}",
            f"{old_id} -> {new_id}",
            f"name={before.name}",
            f"stable_source={before.stable_source} -> {after.stable_source}",
        )

    for stable_id, before, after in renumbered:
        print(
            f"renumbered: type={before.type}",
            f"stable_id={stable_id}",
            f"{before.name} -> {after.name}",
        )

    for stable_id, before, after in identity_changed:
        print(
            f"identity_changed: stable_id={stable_id}",
            f"{before.type}|{before.stable_source}",
            "->",
            f"{after.type}|{after.stable_source}",
        )

    for stable_id in missing_ids:
        before = before_entries[stable_id]
        print(
            f"missing_after: type={before.type}",
            f"stable_id={stable_id}",
            f"name={before.name}",
        )

    for stable_id in new_ids:
        after = after_entries[stable_id]
        print(
            f"new_after: type={after.type}",
            f"stable_id={stable_id} name={after.name}",
        )

    if args.fail_on_diff and (
        missing_ids
        or new_ids
        or stable_id_upgraded
        or identity_changed
        or renumbered
    ):
        raise SystemExit(1)


def register_arguments():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Thermal temperature Tests",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Turn on debug level output for extra info during test run.",
    )

    sub_parsers = parser.add_subparsers(
        help="Thermal test type", dest="test_type", required=True
    )

    monitor_parser = sub_parsers.add_parser("monitor")
    zone_selector = monitor_parser.add_mutually_exclusive_group(required=True)
    zone_selector.add_argument("-n", "--name", type=str)
    zone_selector.add_argument("--stable-id", type=str)
    monitor_parser.add_argument(
        "--zone-type",
        type=str,
        default=None,
        help="Use with --stable-id to further disambiguate zones",
    )
    monitor_parser.add_argument(
        "--zone-count",
        type=int,
        default=None,
        help=(
            "Use with --stable-id: fail unless the group has exactly this "
            "many zones (zone_count from the resource job)"
        ),
    )
    monitor_parser.add_argument(
        "-d",
        "--duration",
        type=int,
        default=60,
        help="the time period to monitor thermal temperature",
    )
    monitor_parser.add_argument(
        "--extra-commands",
        type=str,
        default="stress-ng",
        help=(
            "the command is for increase the system loading, "
            "will apply stress-ng by default"
        ),
    )
    monitor_parser.set_defaults(test_type=thermal_monitor_test)

    dump_parser = sub_parsers.add_parser("dump")
    dump_parser.set_defaults(test_type=dump_thermal_zones)

    snapshot_parser = sub_parsers.add_parser("snapshot")
    snapshot_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write snapshot to a TSV file",
    )
    snapshot_parser.set_defaults(test_type=snapshot_thermal_zones)

    compare_parser = sub_parsers.add_parser("compare")
    compare_parser.add_argument("--before", required=True, type=Path)
    compare_parser.add_argument("--after", required=True, type=Path)
    compare_parser.add_argument(
        "--allow-legacy-id-upgrade",
        action="store_true",
        help=(
            "Best-effort compatibility mode for snapshot comparison across "
            "stable_id algorithm upgrades"
        ),
    )
    compare_parser.add_argument(
        "--fail-on-diff",
        action="store_true",
        help="Exit with status 1 when compare detects any differences",
    )
    compare_parser.set_defaults(test_type=compare_thermal_snapshots)

    args = parser.parse_args()
    return args


def main():
    args = register_arguments()
    if args.debug:
        logger.setLevel(logging.DEBUG)

    args.test_type(args)


if __name__ == "__main__":
    main()
