#!/usr/bin/env python3
"""
A script to monitor interrupts, verify IRQ CPU affinity, and test
interrupt triggers via manual sysfs interaction.
"""

import argparse
import time
import os
import sys
import logging
import copy
from typing import List, Dict

# Define paths and constants
PROC_INTERRUPTS = "/proc/interrupts"
TEST_TIMEOUT = 30

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


class InterruptsTest:
    """
    This class finds IRQs for a device, gets their CPU affinities,
    and runs a test by monitoring for an increase in interrupt counts.
    It is designed to handle devices that may use multiple IRQ numbers.
    """

    def __init__(self, irq_name: str):
        """
        Args:
            irq_name: The name of the interrupt source (e.g., 'test-keys').
        """
        self.irq_name = irq_name
        # It maps each IRQ number to its list of target CPUs.
        # Example: {35: [0, 1], 36: [2, 3]}
        self.irq_numbers = {}
        self.num_cpus = os.cpu_count()
        self.affected_cpu = {}

    def _get_irq_numbers_counts(self) -> Dict[int, List]:
        """
        Finds all IRQ numbers for the given device name.

        Returns:
            True if at least one IRQ number was found, False otherwise.
        """
        logging.info(
            "Searching for IRQ name '%s' in %s...",
            self.irq_name,
            PROC_INTERRUPTS,
        )
        """
        Following logic will mapping self.irq_numbers with initial_counts_map
        initial_counts_map is a mapping of IRQ and the interrupt count of
        all CPUs
        initial_counts_map = { 132: [0, 0, 0, 0],
                               144: [2, 0, 4, 0] }
        """
        with open(PROC_INTERRUPTS, "r") as f:
            for line in f:
                if self.irq_name in line:
                    parts = line.strip().split()
                    # looking for irq_number for matching irq_name
                    irq_str = parts[0].strip().replace(":", "")
                    # Get max CPU index. The index start from 0.
                    max_idx = self.num_cpus + 1
                    # Get interrupts count for each CPU.
                    counts = [
                        int(p) for p in parts[1 : max_idx + 1] if p.isdigit()
                    ]
                    if irq_str.isdigit():
                        # Append every found IRQ number
                        self.irq_numbers[(int(irq_str))] = counts
                    else:
                        # Handle non-numeric IRQs (IPIs)
                        self.irq_numbers[irq_str] = counts

        if not self.irq_numbers:
            logging.error(
                "Could not find any IRQ associated with %s.", self.irq_name
            )

        return self.irq_numbers

    def _get_smp_affinities(self) -> Dict[int, List]:
        """
        Gets the list of CPU cores for each IRQ's affinity.
        IPIs do not have smp_affinity files, so we treat it as all CPUs.

        Returns:
            True if affinities were determined for all IRQs, False otherwise.
        """
        for irq in self.irq_numbers.keys():
            affinity_file = "/proc/irq/{}/smp_affinity".format(irq)
            try:
                with open(affinity_file, "r") as f:
                    affinity_hex = f.read().strip()
            except FileNotFoundError:
                # If smp_affinity file is not found, assume all CPUs are
                # affected.
                affinity_hex = "f" * (
                    self.num_cpus // 4 + 1
                )  # Max possible hex for all CPUs

                """
                The value in smp_affinity is the hex as a bitmask
                for the supported CPUs. For examples:
                The value in smp_affinity is 3, that makes the value
                of mask in binary is 0011. 0011 is mean the IRQ support
                CPU 0 and 1.

                Refer to https://docs.kernel.org/core-api/irq/irq-affinity.html
                for more detail.
                affected_cpus will be a list include the affected cpu core for
                the irq.
                """
                affinity_mask = int(affinity_hex, 16)
                affected_cpus = {
                    cpu
                    for cpu in range(self.num_cpus)
                    if (affinity_mask >> cpu) & 1
                }
                logging.info(
                    "IRQ %s affinity mask '%s' targets CPU(s): %s",
                    irq,
                    affinity_hex,
                    affected_cpus,
                )
                self.affected_cpu[irq] = affected_cpus
            except Exception as e:
                raise SystemError(
                    "Error reading smp_affinity for IRQ %d: %s", irq, e
                )
        return self.affected_cpu

    def run_test(self) -> bool:
        """
        Executes the full interrupt test. It succeeds if any of the monitored
        IRQs shows an increased interrupt count on any of its target CPUs.

        Returns:
            True if an interrupt was detected, False otherwise.
        """

        """
        Store initial counts for all monitored IRQs
        initial_counts = { IRQ_number1: [cpu0_count, cpu1_count, ...],
                           IRQ_number2: [cpu0_count, cpu1_count, ...] }
        """
        initial_counts = copy.deepcopy(self._get_irq_numbers_counts())
        if not initial_counts:
            raise RuntimeError(
                "Could not find IRQs for '{}'.".format(self.irq_name)
            )
        affected_cpus = self._get_smp_affinities()
        logging.info("Initial interrupt counts on target CPUs:")
        for irq, cpus in initial_counts.items():
            logging.info("IRQ %s, CPU counts %s", irq, cpus)

        logging.info(
            "Monitoring for interrupt activity for %d seconds...",
            TEST_TIMEOUT,
        )
        for _ in range(TEST_TIMEOUT):
            current_counts = self._get_irq_numbers_counts()
            if not current_counts:
                continue  # Skip if we failed to read counts
            # Compare current counts to initial counts
            # If any target CPU shows an increase, the test passes
            for irq_num in current_counts.keys():
                # Check if there is any change in interrupt counts
                if current_counts[irq_num] != initial_counts[irq_num]:
                    for index, value in enumerate(current_counts[irq_num]):
                        if value > initial_counts[irq_num][index]:
                            if index in affected_cpus.get(irq_num, []):
                                logging.info(
                                    "SUCCESS: Interrupt detected on IRQ %s!",
                                    irq_num,
                                )
                                logging.info(
                                    "Initial count: %s, Final count: %s",
                                    initial_counts,
                                    current_counts,
                                )
                                return True
            time.sleep(3)

        logging.error(
            "TEST FAILED: No interrupt activity detected on any "
            "monitored IRQ/CPU pair for %s.",
            self.irq_name,
        )
        return False


def dump_resources(interrupt_buttons: str) -> None:
    """
    Print one resource record per button name.

    Names are separated by "|" if the string contains one, else by
    whitespace. Empty and duplicate names are dropped.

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
    >>> dump_resources("")
    """
    delimiter = "|" if "|" in interrupt_buttons else None
    seen = set()
    for record in interrupt_buttons.split(delimiter):
        # Collapse inner whitespace, newlines would break RFC822 output
        name = " ".join(record.split())
        if name and name not in seen:
            seen.add(name)
            print("name: {}\n".format(name))


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Monitor interrupts, verify IRQ CPU affinity "
            "for testing a interrupts button."
        ),
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--name",
        type=str,
        help=(
            "The name of the interrupt source (e.g., 'test-keys') "
            "to find in /proc/interrupts. "
        ),
    )
    parser.add_argument(
        "--dump-resources",
        type=str,
        help="A string of interrupt button names to generate resources for.",
    )

    args = parser.parse_args()
    return args


def main():
    """Main function to orchestrate the interrupt test."""
    logging.basicConfig(
        level=logging.INFO, format="%(message)s", stream=sys.stdout
    )

    args = parse_arguments()

    if args.dump_resources is not None:
        dump_resources(args.dump_resources)
        sys.exit(0)

    if not args.name:
        logging.error("The --name argument is required to run the test.")
        sys.exit(1)

    if os.geteuid() != 0:
        logging.error(
            "This script needs root privileges to access sysfs and /proc."
        )
        sys.exit(1)

    button_test = InterruptsTest(irq_name=args.name)
    if button_test.run_test():
        logging.info("Button Test for '%s' PASSED!", args.name)
    else:
        logging.error("Button Test for '%s' FAILED!", args.name)
        sys.exit(1)


if __name__ == "__main__":
    main()
