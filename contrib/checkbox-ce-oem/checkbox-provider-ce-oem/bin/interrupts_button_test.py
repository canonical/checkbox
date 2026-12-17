#!/usr/bin/env python3
"""
Test a button that raises an interrupt by watching /proc/interrupts.

The button passes if the count of any IRQ with the button's name grows on
any CPU while the user presses it. Every CPU column is checked because an
IRQ can be routed to any CPU (smp_affinity, irqbalance), not only CPU0.
"""

import argparse
import logging
import sys
import time
from typing import NamedTuple

PROC_INTERRUPTS = "/proc/interrupts"
TEST_TIMEOUT = 30
POLL_INTERVAL = 1


class IrqLine(NamedTuple):
    # Per-CPU interrupt count, keyed by the header name, e.g. "CPU0"
    counts: "dict[str, int]"
    # Everything after the counts: chip, hwirq, trigger and device name
    description: str


def parse_interrupts(text: str) -> "dict[str, IrqLine]":
    """
    Parse the content of /proc/interrupts, keyed by IRQ ("135", "IPI0").

    The CPU columns come from the header line, as offline CPUs have no
    column. Lines with fewer counts than CPUs (e.g. "ERR:") are kept.

    >>> irqs = parse_interrupts(
    ...     "      CPU0  CPU2\\n"
    ...     " 135:    1     2  gpio-keys  5 Edge  service button\\n"
    ...     "ERR:     0\\n"
    ... )
    >>> irqs["135"]
    IrqLine(counts={'CPU0': 1, 'CPU2': 2}, \
description='gpio-keys 5 Edge service button')
    >>> irqs["ERR"]
    IrqLine(counts={'CPU0': 0}, description='')
    """
    lines = text.splitlines()
    if not lines:
        return {}
    cpus = lines[0].split()
    irqs: "dict[str, IrqLine]" = {}
    for line in lines[1:]:
        parts = line.split()
        if not parts or not parts[0].endswith(":"):
            continue
        counts: "dict[str, int]" = {}
        for cpu, token in zip(cpus, parts[1:]):
            if not token.isdigit():
                break
            counts[cpu] = int(token)
        description = " ".join(parts[1 + len(counts) :])
        irqs[parts[0][:-1]] = IrqLine(counts, description)
    return irqs


def read_interrupts() -> "dict[str, IrqLine]":
    with open(PROC_INTERRUPTS) as f:
        return parse_interrupts(f.read())


def find_irqs(name: str, irqs: "dict[str, IrqLine]") -> "dict[str, IrqLine]":
    """
    Return the IRQs whose description contains name as whole words.

    >>> irqs = parse_interrupts(
    ...     "    CPU0\\n"
    ...     " 1:   0  gpio-keys 1 Edge s1\\n"
    ...     "10:   0  gpio-keys 2 Edge s10\\n"
    ...     "11:   0  gpio-keys 3 Edge service button\\n"
    ... )
    >>> sorted(find_irqs("s1", irqs))
    ['1']
    >>> sorted(find_irqs("service  button", irqs))
    ['11']
    """
    needle = " {} ".format(" ".join(name.split()))
    return {
        irq: line
        for irq, line in irqs.items()
        if needle in " {} ".format(line.description)
    }


def detect_interrupt(
    name: str, timeout: float = TEST_TIMEOUT, interval: float = POLL_INTERVAL
) -> None:
    """
    Wait until an IRQ named name counts up on any CPU.

    Raises SystemExit if no such IRQ exists or none fires before timeout.
    """
    initial = find_irqs(name, read_interrupts())
    if not initial:
        raise SystemExit(
            "No IRQ named '{}' found in {}".format(name, PROC_INTERRUPTS)
        )
    for irq, line in sorted(initial.items()):
        logging.info("IRQ %s (%s): %s", irq, line.description, line.counts)

    logging.info(
        "Press and release the '%s' button within %d seconds.",
        name,
        timeout,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(interval)
        current = read_interrupts()
        for irq, before in sorted(initial.items()):
            after = current.get(irq)
            if after is None:
                continue
            for cpu, count in sorted(after.counts.items()):
                if count > before.counts.get(cpu, count):
                    logging.info(
                        "Interrupt detected on IRQ %s (%s): %d -> %d",
                        irq,
                        cpu,
                        before.counts[cpu],
                        count,
                    )
                    return
    raise SystemExit(
        "No interrupt detected for '{}' within {} seconds".format(
            name, timeout
        )
    )


def dump_resources(interrupt_buttons: str) -> None:
    """
    Print one resource record per button name.

    Names are separated by "|" if the string contains one, else by
    whitespace. Empty and duplicate names are dropped. Raises SystemExit
    if no name is given.

    >>> dump_resources("s1  s2 s1 ")
    name: s1
    <BLANKLINE>
    name: s2
    <BLANKLINE>
    >>> dump_resources(" s1 button | s2 button|")
    name: s1 button
    <BLANKLINE>
    name: s2 button
    <BLANKLINE>
    """
    delimiter = "|" if "|" in interrupt_buttons else None
    names: "list[str]" = []
    for record in interrupt_buttons.split(delimiter):
        # Collapse inner whitespace, newlines would break RFC822 output
        name = " ".join(record.split())
        if name and name not in names:
            names.append(name)
    if not names:
        raise SystemExit("INTERRUPTS_BUTTONS is not set or empty")
    for name in names:
        print("name: {}\n".format(name))


def parse_arguments(argv: "list[str] | None" = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Test buttons that raise an interrupt."
    )
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True

    detect = subparsers.add_parser(
        "detect", help="Wait for the button's interrupt to fire."
    )
    detect.add_argument(
        "--name",
        required=True,
        help="Device name of the IRQ in /proc/interrupts, e.g. 'gpio-keys'.",
    )
    detect.add_argument(
        "--timeout",
        type=int,
        default=TEST_TIMEOUT,
        help="Seconds to wait for the interrupt (default: %(default)s).",
    )

    dump = subparsers.add_parser(
        "dump-resources", help="Print a resource record per button name."
    )
    dump.add_argument(
        "--buttons",
        required=True,
        help="Button names separated by spaces, or by '|' if any has one.",
    )
    return parser.parse_args(argv)


def main(argv: "list[str] | None" = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(message)s", stream=sys.stdout
    )
    args = parse_arguments(argv)
    if args.command == "dump-resources":
        dump_resources(args.buttons)
    else:
        detect_interrupt(args.name, args.timeout)
        logging.info("Button test for '%s' passed", args.name)


if __name__ == "__main__":
    main()
