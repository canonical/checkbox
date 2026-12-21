# Lenovo Trusted AI Controller (TAC) Tests

The Lenovo Trusted AI Controller (TAC) is a secure element on some Lenovo
devices. It stores up to 8 keys, addressed by the key handles
`0x8000`-`0x8007`. Each key is protected by a 32-byte password and carries a
16-byte ID.

Software reaches the TAC through method 99 (`GetDataByPackage`) of the Lenovo
"Other Mode" WMI interface. The `lenovo-wmi-other` kernel driver exposes that
method as the character device `/dev/tacN`: one `write()` sends a request of
1-100 bytes, and one `read()` on the same open file returns
`<le32 DataSize><Data>`.

The tests check that the kernel exposes the TAC, and run the full key
lifecycle (provision, read back, clear) on each key handle. All test logic is
in `bin/lenovo_tac.py`.

## Common setup

Enable the TAC tests with the `has_lenovo_tac` manifest entry:

```ini
[manifest]
has_lenovo_tac = true
```

Set it to `true` only when the device vendor states that the device has a
TAC. The tests do not check the platform, the BIOS capability or the TAC
version: the manifest entry is the claim that the TAC is there. This is
needed because the driver creates `/dev/tac0` on every device with the
"Other Mode" WMI interface, also when there is no TAC.

The tests need:

- a kernel with the `lenovo-wmi-other` driver that creates `/dev/tacN`
  (the `debugfs` interface of other versions of the driver is not supported);
- a TAC that the BIOS reports as ready. When it is not ready, the TAC returns
  status `0x81` for every key command.

To check the TAC by hand before you run the tests, send `GET_VERSION`
(`0x5A`) as root:

```bash
sudo bash -c 'exec 3<> /dev/tac0; printf "\x5A" >&3; od -An -tx1 -v <&3'
```

The expected output is `04 00 00 00 01 00 02 00`: 4 data bytes, base `1`
(LA1) and interface specification `1.2`.

## `lenovo-tac/check-interface`

Checks that at least one `/dev/tacN` character device exists. It does not
send a command to the TAC and does not depend on the resource job, so a TAC
that does not answer cannot hide this result.

## `lenovo_tac_handle`

Resource job. Sends `GET_VERSION` to each `/dev/tacN` and prints one record
for each node and each key handle that is not ignored:

```
node: tac0
handle: 0x8000
base: LA1
```

`base` is `LA1`, `LA3`, or `unknown` when the TAC does not answer
`GET_VERSION`. Ignored handles are listed on stderr. The job fails when
`LENOVO_TAC_IGNORE_HANDLES` has a value that is not valid.

## `lenovo-tac/{node}-key-lifecycle-{handle}`

Template job, generated from `lenovo_tac_handle`, for example
`lenovo-tac/tac0-key-lifecycle-0x8003`. It is **destructive**: it writes keys
to the TAC. The job:

1. Checks that the TAC is LA1 based. An LA3 TAC has no commands to read keys
   back, so no jobs are generated for it. For `base: unknown`, jobs are
   generated and fail with the reason.
2. Checks with `GET_ID` that the handle is empty. If it holds a key, the job
   fails and does not change the key.
3. Sends `PROVISION` with a random password and ID until the TAC returns the
   handle under test. `PROVISION` always takes handle `0x8000` and the EC
   selects a free key, so the test cannot choose the handle directly; it
   creates throw-away keys on the lower free handles first. `PROVISION`
   never overwrites a key that is in use.
4. Reads the key two times with `GET_KEY` and checks that it is not all zero
   and that it does not change, then checks the ID with `GET_ID`.
5. Clears every key that it created with `CLEAR_KEY`, also when a step
   fails, and checks with `GET_ID` that these handles are empty. It never
   sends `CLEAR_ALL`.

The TAC locks `GET_KEY` until the next boot after 10 wrong passwords. The job
sends `GET_KEY` only with the password that it provisioned.

When `PROVISION` returns status `0x81`, the job fails with a message that
`0x81` also means that the BIOS sees the TAC as not ready.

### Optional environment variables

Use these variables in the launcher `[environment]` section when needed:

| Variable                    | Description | Default |
|-----------------------------|-------------|---------|
| `LENOVO_TAC_IGNORE_HANDLES` | Key handles that get no lifecycle job, for example handles that hold production keys. A list of `tacN:0x800X` (one node) or `0x800X` (all nodes), separated by spaces or commas. | Not set |

### Example launcher environment

Skip the production key on handle `0x8000` of `tac0` and handle `0x8007` of
all nodes:

```ini
[environment]
LENOVO_TAC_IGNORE_HANDLES = tac0:0x8000 0x8007
```

## Running the script by hand

```bash
sudo lenovo_tac.py check-interface
sudo lenovo_tac.py resource
sudo lenovo_tac.py version --node tac0
sudo lenovo_tac.py get-id --node tac0 --handle 0x8000
sudo lenovo_tac.py lifecycle --node tac0 --handle 0x8003   # destructive
```

## Test plans

- `lenovo-tac-automated`: `lenovo-tac/check-interface`. Safe to run on any
  device.
- `lenovo-tac-destructive`: `lenovo-tac/check-interface` and the
  `key-lifecycle` jobs. Run it only on test devices, and put the handles with
  production keys in `LENOVO_TAC_IGNORE_HANDLES`.
- `lenovo-tac-full`: both of the above.
