#!/usr/bin/env python3
"""Print the DIGITAL_IO_LOOPBACK_GPIO pairs as Checkbox resource records.

DIGITAL_IO_LOOPBACK_GPIO is a space-separated list of
do_port:do_gpio_pin:di_port:di_gpio_pin[:inverted] entries.
"""

import os

KEYS = ("DO", "DO_GPIO", "DI", "DI_GPIO")


def parse_mapping(mapping):
    """Return one dict per entry; raise ValueError on a malformed entry."""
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
        record = dict(zip(KEYS, fields))
        record["INVERTED"] = "true" if len(fields) == 5 else "false"
        records.append(record)
    return records


def main():
    try:
        records = parse_mapping(os.environ.get("DIGITAL_IO_LOOPBACK_GPIO", ""))
    except ValueError as err:
        raise SystemExit(err)
    for record in records:
        for key, value in record.items():
            print("{}: {}".format(key, value))
        print()


if __name__ == "__main__":
    main()
