# PCIe Tests

The PCIe tests check three things:

- The speed and width of each PCIe link.
- The AER (Advanced Error Reporting) error counters.
- The PCI devices that you expect on the board (optional).

`pcie_test.py` is the helper script behind every job. It reads sysfs
only. It does not use `lspci`.

## Jobs

| Job id | What it tests and the pass rule | Manifest | Variable | Runs as |
|---|---|---|---|---|
| `ce-oem-pcie/link-list` | Resource job. One record for each PCIe link, except a link with current width 0. | - | - | root |
| `ce-oem-pcie/check-link-list-resource` | Runs the link resource command. Fails when the command fails or lists no link. | `has_pcie` | - | root |
| `ce-oem-pcie/link-speed-width-BDF_ID` | One job for each link. Passes when the same device (same vendor:device ID) is still at the address, and the link meets the expected value. With an entry, speed and width must meet it. With no entry, only the width must meet the computed value. | `has_pcie` | `PCIE_EXPECTED_DEVICES` (optional) | root |
| `ce-oem-pcie/expected-device-list` | Resource job. One record for each entry in `PCIE_EXPECTED_DEVICES`. | - | `PCIE_EXPECTED_DEVICES` | normal user |
| `ce-oem-pcie/check-expected-device-list-resource` | Runs the expected device resource command. Fails when the variable is malformed. Passes when the variable is empty. | `has_pcie` | `PCIE_EXPECTED_DEVICES` | normal user |
| `ce-oem-pcie/expected-device-KEY_ID` | One job for each entry. Passes when at least COUNT devices match KEY. When the entry has SPEED:WIDTH, at least COUNT of them must also have a link at that speed and width or better. | `has_pcie` | `PCIE_EXPECTED_DEVICES` | root |
| `ce-oem-pcie/aer-errors` | Passes when no device and no root port reports fatal or non-fatal AER errors. Correctable errors are shown, but they do not fail the job. Fails when no device has AER counters. | `has_pcie_aer` | - | normal user |

`BDF_ID` is the PCI address with `_` for `:` and `.`, for example
`0000_01_00_0`. `KEY_ID` is the KEY of the entry in the same form, for
example `1234_5678`.

The link, expected device and AER jobs use `flags: also-after-suspend`.
Checkbox makes an `after-suspend-` copy of each of them.

## Test plans

- `ce-oem-pcie-automated`: all jobs above.
- `after-suspend-ce-oem-pcie-automated`: the `after-suspend-` copies of
  the link, expected device and AER jobs.
- `ce-oem-pcie-full`: both plans above.

The two automated plans are in `ce-oem-automated` and
`after-suspend-ce-oem-automated`. There are no manual PCIe jobs.

## How the link check works

A link has two ends:

- The upper end is a root port, a switch downstream port or a
  PCI/PCI-X to PCIe bridge.
- The lower end is an endpoint, a legacy endpoint, a switch upstream
  port or a PCIe to PCI/PCI-X bridge.

The script reads the port type of each device from its PCI
configuration space (the `config` file in sysfs). Only root can read
this part of the file. Thus the link jobs run as root.

These devices are not links and get no job:

- Devices on the root bus, for example root ports and integrated
  devices. They have no upper end.
- Virtual functions (SR-IOV). They have a `physfn` link in sysfs.
- The internal connection between a switch upstream port and its
  downstream ports.
- A link with current width 0. It has no link partner.

An upper end has only one link. When more than one device is below the
same upper end (for example the functions of a multi-function device),
the script makes one record, from the device with the lowest address.

The `link-list` resource job lists every link that it finds. It leaves
out only a link with current width 0. When the job cannot read a link
value, it lists the link, and the link job then reports the fault.

When a device is in runtime suspend (`power/runtime_status` is
`suspended`, `suspending` or `resuming`), its link values are not valid.
Thus the link and expected device jobs hold the device on while they
read its link. When `power/control` is not `on`, they write `on`, wait
up to 5 seconds while the device is in one of these states, read the
values, and then write back the old `power/control` value. The
`link-list` resource job does not change the power control setting. It
lists a device in runtime suspend without reading its link values. But
the kernel can resume a device in D3cold to read its configuration
space.

### Expected speed and width

The script finds the expected value in this order:

1. The `PCIE_EXPECTED_DEVICES` entry for the PCI address of the device,
   if the entry has SPEED:WIDTH.
2. The `PCIE_EXPECTED_DEVICES` entry for the vendor:device ID of the
   device, if the entry has SPEED:WIDTH.
3. Computed: the lower `max_link_speed` of the two ends, and the lower
   `max_link_width` of the two ends.

The job prints the source of the expected value.

The pass rule depends on the source:

- Expected value from an entry: the job passes when the current speed
  and the current width are equal to or more than the entry.
- Computed value: the job passes when the current width is equal to or
  more than the computed width. A lower speed does not fail the job.
  The job prints a note. A device can lower its link speed to save
  power, for example an idle GPU, and the script cannot tell this from
  a fault. To fail on speed, add an entry with SPEED:WIDTH for the
  device.

The job fails when it cannot measure the link. This occurs when a value
is `Unknown`, when a width is not 1, 2, 4, 8, 12, 16 or 32, or when the
device does not leave runtime suspend.

## Set the manifest

The jobs use two manifest entries:

| Manifest entry | Answer `true` when | Answer `false` when |
|---|---|---|
| `com.canonical.contrib::has_pcie` | The platform has at least one PCIe device or a PCIe slot with a card in it. | The platform has no PCIe controller, or nothing is connected to it. |
| `com.canonical.contrib::has_pcie_aer` | The command below shows one or more files. | The command below shows `No such file or directory`. |

To find out if the platform has AER counters, run:

```bash
ls /sys/bus/pci/devices/*/aer_dev_fatal
```

Set the entries in the launcher `[manifest]` section. Use the full id
with the `com.canonical.contrib::` namespace:

```ini
[manifest]
com.canonical.contrib::has_pcie = true
com.canonical.contrib::has_pcie_aer = true
```

## Set `PCIE_EXPECTED_DEVICES`

This variable is optional. It tells the jobs which devices must be on
the board, and which link they must have.

### Format

Each entry has this format:

```text
KEY[xCOUNT][=SPEED:WIDTH]
```

| Part | Meaning |
|---|---|
| `KEY` | A vendor:device ID with 4 + 4 hex digits, for example `1234:5678`. Or a full PCI address with the domain, for example `0000:01:00.0`. Write hex without `0x`. Upper case and lower case are the same. |
| `xCOUNT` | Optional. The minimum number of devices that must match the KEY. The default is 1. Use it only with an ID key. With an address key, COUNT can only be 1. |
| `=SPEED:WIDTH` | Optional. The expected link. SPEED is in GT/s, for example `8.0`. WIDTH is the number of lanes: 1, 2, 4, 8, 12, 16 or 32. |

Put spaces, commas or both between entries. Use each KEY only one time.
A malformed entry makes the jobs fail with a message that shows the
entry.

Which job uses which part of an entry:

| Part | `expected-device-KEY_ID` job | `link-speed-width-BDF_ID` job |
|---|---|---|
| `KEY` | Finds the matching devices. | Finds the entry for the device: the address entry first, then the ID entry. |
| `xCOUNT` | The minimum number of matching devices. | Not used. |
| `=SPEED:WIDTH` | At least COUNT matching devices must have a link at this speed and width or better. | Replaces the computed expected value. |

### Where to set it

Set the variable in the launcher `[environment]` section.

### Examples

One device with the ID `1234:5678` must be present:

```ini
[environment]
PCIE_EXPECTED_DEVICES = 1234:5678
```

Two devices with the ID `1234:5678` must be present, and both must have
a link at 8.0 GT/s x1 or better:

```ini
[environment]
PCIE_EXPECTED_DEVICES = 1234:5678x2=8.0:1
```

The full form. Two devices with the ID `1234:5678` at 8.0 GT/s x1, one
device with the ID `abcd:0001` at 16.0 GT/s x4, and a device at the
address `0000:03:00.0`. The slot of that device is wired with 2 lanes,
thus its link job expects 8.0 GT/s x2 and not the computed value:

```ini
[environment]
PCIE_EXPECTED_DEVICES = 1234:5678x2=8.0:1, abcd:0001=16.0:4, 0000:03:00.0=8.0:2
```

### Find the values on a device

To list the PCI address and the vendor:device ID of each device, run:

```bash
for d in /sys/bus/pci/devices/*; do
    echo "$(basename "$d") $(cut -c3- "$d/vendor"):$(cut -c3- "$d/device")"
done
```

If `lspci` is installed, `lspci -nn -D` shows the same data. The
address is at the start of the line, and the ID is in `[....:....]` at
the end.

To read the current link of a device, run:

```bash
cat /sys/bus/pci/devices/0000:01:00.0/current_link_speed
cat /sys/bus/pci/devices/0000:01:00.0/current_link_width
```

For example, `8.0 GT/s PCIe` and `2` give `=8.0:2`. Read these values
on a known good board, and use them in the entry.

### When the variable is empty

- The jobs `ce-oem-pcie/expected-device-KEY_ID` are not made.
- `ce-oem-pcie/check-expected-device-list-resource` passes.
- The link jobs use the computed expected value.

## AER check

The `ce-oem-pcie/aer-errors` job reads these sysfs files of each device,
when they are present:

- `aer_dev_fatal`, `aer_dev_nonfatal` and `aer_dev_correctable`. The
  job uses the total line (`TOTAL_ERR_FATAL`, `TOTAL_ERR_NONFATAL`,
  `TOTAL_ERR_COR`) and shows each error name that is not 0.
- `aer_rootport_total_err_fatal`, `aer_rootport_total_err_nonfatal` and
  `aer_rootport_total_err_cor` of root ports. These count the errors
  that the devices below the root port sent to it. The job shows them
  separately from the device counters.

The job fails when a device or a root port has fatal or non-fatal
errors, or when a file that is present cannot be read. The job also
fails when no device has AER counters. Correctable errors do not fail
the job.

The counters count from boot. They do not go back to 0 after suspend.
Thus the after-suspend job also shows the errors from before the
suspend. To clear the counters, reboot the device.

## Troubleshooting

| Message | Meaning | Action |
|---|---|---|
| `the link is slower or narrower than expected` | The current width is less than the expected value, or the current speed is less than the speed of an entry. | Check that the card is fully in the slot, and check the cable. If the slot on this board is wired with fewer lanes than the port reports, add an entry with the correct SPEED:WIDTH for the device to `PCIE_EXPECTED_DEVICES`. |
| `cannot read the PCI capabilities of ...: run as root` | The script did not run as root. Without root, the kernel gives only the first 64 bytes of the PCI configuration space. | Run the job as root. The link and expected device jobs set `user: root`. To run the script by hand, use `sudo`. |
| `no PCIe link with a link partner was found, but the has_pcie manifest entry says that the platform has PCIe` | `has_pcie` is `true`, but no link was found, or all links have current width 0. | Make sure that the PCIe devices are connected. Read the `Note:` lines of the job, which tell which link is down. If the platform has no PCIe devices, set `has_pcie` to `false`. |
| `no PCI device has AER counters` | The kernel or the PCIe controller does not report AER errors. | Set `has_pcie_aer` to `false`. |
| `device fatal errors`, `device non-fatal errors`, `root port fatal errors`, `root port non-fatal errors` | A device or a root port reported AER errors after boot. | Read `dmesg` for lines with `AER:`. After a known event, reboot to clear the counters, and run the test again. |
| `... is not on the PCI bus` | The device is not in sysfs. For example, it did not come back after suspend. | Read `dmesg` and report a bug. |
| `the device at ... is ..., not ...` | A different device is now at this address. | Check if a card was changed, or if the firmware changed the addresses. |
| `the link of ... is down (current width 0)` | The device has no link partner now. | Check the card and the cable, and read `dmesg`. |
| `cannot measure the link of ...` | A link value is not valid, or the device did not leave runtime suspend. | Read the values in the message. Read `dmesg`. |
| `PCIE_EXPECTED_DEVICES entry '...': ...` | The entry is malformed. The message tells which part is wrong. | Correct the entry. See [Format](#format). |
| `fewer devices than expected` | Fewer devices match the KEY, or fewer of them meet SPEED:WIDTH, than COUNT. | Read the `Found:` and `Met:` lines. Make sure that all devices are connected. |

## Limits

- An ID key proves that a device is present. It does not prove which
  slot the device is in.
- An address key accepts any device at that address. Only the link job
  also checks the vendor:device ID at the address.
- When more than one device is below the same upper end, the link job
  uses the device with the lowest address. An address entry for a
  different device below that upper end is not used by a link job.
- The computed expected value is the lower maximum of the two link ends.
  A slot that is wired with fewer lanes than the port reports fails,
  until you add an entry for the device.
- With no entry, a link that trained at a lower speed passes with a
  note. The script cannot tell a fault from a device that lowers its
  speed to save power. Add an entry to make the job fail on speed.
- An entry with SPEED:WIDTH for a device that lowers its speed at idle
  must use the idle speed, or the job fails at idle.
- The script needs the kernel sysfs link attributes
  (`current_link_speed`, `current_link_width`, `max_link_speed`,
  `max_link_width`) and, for the AER job, the `aer_*` attributes.
- Devices on the root bus are not checked, because a link needs an
  upper end.
- The tests are not validated with Ubuntu Core confinement yet.
