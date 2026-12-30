#!/usr/bin/env python3
"""Display FRU product information for comparison with the BMC Web UI."""

import subprocess

PRODUCT_FIELDS = (
    (
        "Product Information Area Format Version",
        "Product Information Area Format Version",
    ),
    ("Language", "Product Language"),
    ("Product Manufacturer", "Product Manufacturer Name"),
    ("Product Name", "Product Name"),
    ("Product Part Number", "Product Part/Model Number"),
    ("Product Version", "Product Version"),
    ("Product Serial Number", "Product Serial Number"),
    ("Asset Tag", "Product Asset Tag"),
    ("FRU File ID", "FRU File ID"),
    ("Product Extra", "Product Custom Info"),
)


def product_rows(output: str) -> "list[list[tuple[str, str]]]":
    rows: "list[list[tuple[str, str]]]" = []
    for block in output.split("\nFRU Inventory Device:"):
        fields: "dict[str, list[str]]" = {}
        for line in block.splitlines():
            key, sep, value = line.strip().partition(":")
            if not sep or not value.strip():
                continue
            # FreeIPMI uses the same File ID label in the earlier board area.
            if key.startswith("FRU Product ") or (
                key == "FRU FRU File ID" and fields
            ):
                fields.setdefault(key[4:], []).append(value.strip())
        row = [
            (label, "; ".join(fields.get(key, [])) or "N/A")
            for label, key in PRODUCT_FIELDS
        ]
        if any(value != "N/A" for _, value in row[2:]):
            rows.append(row)
    if not rows:
        raise ValueError("No FRU product information found")
    return rows


def main() -> None:
    try:
        output = subprocess.check_output(
            [
                "ipmi-fru",
                "--driver-type=OPENIPMI",
                "--driver-device=/dev/ipmi0",
                "--verbose",
            ],
            timeout=240,
            universal_newlines=True,
        )
        width = max(len(label) for label, _ in PRODUCT_FIELDS) + 1
        for index, row in enumerate(product_rows(output)):
            if index:
                print()
            for label, value in row:
                safe = "".join(c for c in value if c.isprintable()).strip()
                if safe.lower() in ("", "unknown", "not specified"):
                    safe = "N/A"
                print(f"  {label + ':':<{width}}  {safe}")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit(f"Cannot read FRU information: {error}") from error


if __name__ == "__main__":
    main()
