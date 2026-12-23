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
lifecycle (generate, read back, clear) on each key handle. All test logic is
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
- a BIOS with working TAC key commands. On an older BIOS (for example
  `WACN13WW`), `GET_ID` returns status `0x01` and `GENERATE_KEY` returns
  `0x81`, so every key-lifecycle job fails.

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

## `lenovo_tac_resource`

Resource job. Sends `GET_VERSION` to each `/dev/tacN` and prints one record
for each node and each key handle of its TAC hardware base that is not
ignored:

```
node: tac0
handle: 0x8000
base: LA1
key_store: True
```

`key_store` is `True` for a base with the key commands (LA1) and `False` for
a base without them (LA3). The key-lifecycle template has
`template-filter: lenovo_tac_resource.key_store == 'True'` (resource values are
strings, so it compares with `'True'`), so only a base with a key store gets
key-lifecycle jobs. A new base needs no change in the filter.

When the TAC does not answer `GET_VERSION`, `base` is `unknown` and
`key_store` is `False`: the records are printed for the key handles of all
the known bases (`0x8000`-`0x8007` today), but no key-lifecycle job is made.
`lenovo-tac/check-interface` still checks that `/dev/tacN` exists. Ignored handles are listed on stderr. The
job fails when `LENOVO_TAC_IGNORE_HANDLES` has a value that is not valid.

## `lenovo-tac/{node}-key-lifecycle-{handle}`

Template job, generated from each `lenovo_tac_resource` record with
`key_store: True`, for example `lenovo-tac/tac0-key-lifecycle-0x8003`. It is **destructive**: it writes keys
to the TAC. The job:

1. Checks that the TAC base has key commands (LA1) and that the handle is
   valid for that base.
2. Checks with `GET_ID` that the handle is empty. An empty handle returns
   status `0x00` and an ID of 16 `0xFF` bytes. If the handle holds a key, the
   job fails and does not change the key. If `GET_ID` fails, the job fails.
3. Sends `GENERATE_KEY` with a random password and ID until the TAC returns the
   handle under test. The input handle of `GENERATE_KEY` is always `0x8000`
   (spec section 3); the EC selects the lowest free handle and returns it. The
   test cannot choose the handle directly, so it creates throw-away keys on
   the lower free handles first, and checks that each returned handle is the
   lowest free one. `GENERATE_KEY` never overwrites a key that is in use.
   A lower handle in `LENOVO_TAC_IGNORE_HANDLES` that is empty also gets a
   throw-away key, which is cleared in step 5.
4. Reads the key two times with `GET_KEY` and checks that it is not all zero
   and that it does not change, then checks the ID with `GET_ID`.
5. Clears every key that it created with `CLEAR_KEY`, also when a step
   fails, and checks with `GET_ID` that these handles are empty. It never
   sends `CLEAR_ALL`.

The TAC locks `GET_KEY` until the next boot after 10 wrong passwords. The job
sends `GET_KEY` only with the password that it sent with `GENERATE_KEY`.

When a key command fails, the job gives the status and its meaning from the
spec, for example `GENERATE_KEY` `0x80` no free key available, `0x81` other
fail (`GENERATE_KEY` failed), and `GET_KEY`/`GET_ID` `0x01` fail.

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

## Supported TAC hardware bases

`GET_VERSION` (`0x5A`) returns the base ID. The script selects the class of
that base, and the class keeps the values from the specification:

| Base ID | Class    | Parent class   | Commands | Key lifecycle jobs |
|---------|----------|----------------|----------|--------------------|
| `1`     | `TacLA1` | `KeyStoreTac`  | `0xCA` generate key, `0xCB` get key, `0xCC` get ID, `0xCD` clear key, `0xCE` clear all | yes |
| `3`     | `TacLA3` | `ClearableTac` | `0x30` clear key, `0x31` clear all, `0x32` enable GenKey | no (`key_store: False`; no command reads a key back) |

The LA3 commands and the LA1 clear all command are methods of the classes
only. No job uses them.

To add a new base, add one subclass in `bin/lenovo_tac.py`: of `KeyStoreTac`
when the base supports `GENERATE_KEY` (this gives it the key-lifecycle
jobs, run by `KeyLifecycle`), of `ClearableTac` when it has only the
clear commands, else of `Tac`. Set `BASE_ID`, `NAME` and
`HANDLES` (required) and the
values that are different from the parent class (command codes, lengths,
`GENERATE_KEY_STATUS`, `GET_KEY_STATUS`, `GET_ID_STATUS`, `EMPTY_ID`). The
subclass registers itself; the resource job,
the jobs and the test plans do not change. For example, a base that uses
the LA1 commands with 16 key handles:

```python
class TacLA5(TacLA1):
    BASE_ID = 5
    NAME = "LA5"
    HANDLES = range(0x8000, 0x800F + 1)  # 0x8000-0x800F
```

## Test plans

- `lenovo-tac-automated`: `lenovo-tac/check-interface` and the
  `key-lifecycle` jobs. The `key-lifecycle` jobs write keys to the TAC, so put
  the handles with production keys in `LENOVO_TAC_IGNORE_HANDLES`.
- `lenovo-tac-full`: `lenovo-tac-automated`.
