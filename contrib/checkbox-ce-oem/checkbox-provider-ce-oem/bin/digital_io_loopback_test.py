#!/bin/python3
import time
import os
from argparse import ArgumentParser, RawTextHelpFormatter


class DigitalIOSysFsController:

    TEST_STATES = (0, 1)
    ROOT_PATH = "/sys/class/gpio"

    def __init__(self):
        pass

    def run_test(self, out_port, in_port, inverted=False):
        """Launch GPIO test

        Args:
            out_port (str): the gpio port of DO
            in_port (str): the gpio port of DI
            inverted (bool): the DI reads the inverse of the DO value

        Raises:
            SystemExit: exit with the test result
        """
        print(
            "# GPIO loopback test. out:{}, in:{}{}".format(
                out_port, in_port, ", inverted" if inverted else ""
            )
        )
        raise SystemExit(not self.loopback_test(out_port, in_port, inverted))

    def check_gpio_node(self, port):
        """Check the GPIO port is exists

        Args:
            port (str): the gpio port
        """
        return os.path.exists("{}/gpio{}".format(self.ROOT_PATH, port))

    def set_gpio(self, port, value):
        """Write the value to GPIO port

        Args:
            port (str): the gpio port
            value (str): 0 or 1
        """
        print("# Set GPIO {} value to {}".format(port, value))
        with open("{}/gpio{}/value".format(self.ROOT_PATH, port), "wt") as fp:
            fp.write("{}\n".format(value))

    def read_gpio(self, port):
        """Read the value from GPIO port

        Args:
            port (str): the gpio port

        Returns:
            value (str): the value of gpio port
        """
        with open("{}/gpio{}/value".format(self.ROOT_PATH, port), "r") as fp:
            value = fp.read().strip()
        print("# Read GPIO {}, value is {}".format(port, value))
        return value

    def set_direction(self, port, value):
        """Set direction for GPIO port

        Args:
            port (str): the gpio port
            direction (str): the direction of gpio port
        """
        print("# Set GPIO {} direction to {}".format(port, value))
        with open(
            "{}/gpio{}/direction".format(self.ROOT_PATH, port), "w"
        ) as fp:
            fp.write("{}\n".format(value))

    def configure_gpio(self, port, direction):
        """Initial and configure GPIO port

        Args:
            port (str): the gpio port
            direction (str): the direction of gpio port

        Raises:
            IOError: raise error if any issue
        """
        try:
            # Export GPIO
            if not self.check_gpio_node(port):
                with open("{}/export".format(self.ROOT_PATH), "w") as fexport:
                    fexport.write("{}\n".format(port))

            if not self.check_gpio_node(port):
                print("Failed to export GPIO {}\n".format(port))

            # Set direction
            self.set_direction(port, direction)
        except Exception as err:
            raise IOError(
                "{} \nError: Failed to configure GPIO {} to {}".format(
                    err, port, direction
                )
            )

    def loopback_test(self, out_port, in_port, inverted=False):
        """Launch GPIO loopback test

        Args:
            out_port (str): the gpio port of DO
            in_port (str): the gpio port of DI
            inverted (bool): the DI reads the inverse of the DO value

        Returns:
            result (bool): the test result
        """
        result = True
        self.configure_gpio(out_port, "out")
        self.configure_gpio(in_port, "in")

        for state in self.TEST_STATES:
            value = self.read_gpio(in_port)
            print("Initial GPIO {} value is {}".format(in_port, value))

            self.set_gpio(out_port, state)
            time.sleep(1)
            real_state = self.read_gpio(in_port)
            expected = 1 - state if inverted else state

            if int(real_state) != expected:
                str_match = "mismatch"
                result = False
            else:
                str_match = "match"
            print(
                "# Digital state {}. expected: {} real: {}\n".format(
                    str_match, expected, real_state
                )
            )
        return result


def parse_mapping(mapping):
    """Parse DIGITAL_IO_LOOPBACK_GPIO into resource records

    Args:
        mapping (str): space-separated
            do_port:do_gpio_pin:di_port:di_gpio_pin[:inverted] entries

    Raises:
        ValueError: an entry is malformed

    Returns:
        records (list): one dict per entry
    """
    mandatory_mapping_keys = ("DO", "DO_GPIO", "DI", "DI_GPIO")
    records = []
    for entry in mapping.split():
        fields = entry.split(":")
        if len(fields) not in (4, 5) or not all(fields[:4]):
            raise ValueError(
                'Invalid entry "{}", expected '
                "do_port:do_gpio_pin:di_port:di_gpio_pin[:inverted]".format(
                    entry
                )
            )
        if len(fields) == 5 and fields[4] != "inverted":
            raise ValueError(
                'Unknown option "{}" in "{}"'.format(fields[4], entry)
            )
        record = dict(zip(mandatory_mapping_keys, fields))
        record["INVERTED"] = "true" if len(fields) == 5 else "false"
        records.append(record)
    return records


def print_resource(args):
    try:
        records = parse_mapping(os.environ.get("DIGITAL_IO_LOOPBACK_GPIO", ""))
    except ValueError as err:
        raise SystemExit(err)
    for record in records:
        for key, value in record.items():
            print("{}: {}".format(key, value))
        print()


def run_loopback(args):
    obj = DigitalIOSysFsController()
    obj.run_test(args.do_pin, args.di_pin, args.inverted)


def main():
    parser = ArgumentParser(formatter_class=RawTextHelpFormatter)
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True

    resource = subparsers.add_parser(
        "resource",
        formatter_class=RawTextHelpFormatter,
        help="Print the DIGITAL_IO_LOOPBACK_GPIO pairs as resource records",
    )
    resource.set_defaults(func=print_resource)

    test = subparsers.add_parser(
        "test",
        formatter_class=RawTextHelpFormatter,
        help="Run the loopback test on one DO-DI pair",
    )
    test.add_argument(
        "-o", "--do_pin", help="Provide the gpio pin of digital output port."
    )
    test.add_argument(
        "-i", "--di_pin", help="Provide the gpio pin of digital input port."
    )
    test.add_argument(
        "--inverted",
        action="store_true",
        help=(
            "Expect the DI to read the inverse of the value written to the\n"
            "DO (the DO or the DI is active-low)."
        ),
    )
    test.set_defaults(func=run_loopback)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
