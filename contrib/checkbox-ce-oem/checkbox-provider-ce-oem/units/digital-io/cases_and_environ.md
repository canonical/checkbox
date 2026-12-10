
## <a id='top'>environ keys for digital-io tests</a>

- DIGITAL_IO_LOOPBACK_GPIO
    - Affected Test Cases:
        - [ce-oem-digital-io/loopback_mapping_gpio](#ce-oem-digital-io/loopback_mapping_gpio)
- DIGITAL_IO_LOOPBACK_SERIAL
    - Affected Test Cases:
        - [ce-oem-digital-io/loopback_mapping_serial](#ce-oem-digital-io/loopback_mapping_serial)

## Detailed test cases contains environ variable
### <a id='ce-oem-digital-io/loopback_mapping_gpio'>ce-oem-digital-io/loopback_mapping_gpio</a>
- **summary:**
Generates a digital I/O loopback ports mapping for digital I/O loopback test

- **description:**
```
A digital I/O loopback ports mapping. By giving a pair of digital I/O port on machnie to generates test jobs.
Usage of parameter:
    DIGITAL_IO_LOOPBACK_GPIO=do_port:do_gpio_pin:di_port:di_gpio_pin[:inverted] ...
Add ":inverted" when the DI reads the inverse of the value written to
the DO (the DO or the DI is active-low).
e.g. DIGITAL_IO_LOOPBACK_GPIO=1:733:2:765 3:734:4:766:inverted
```

- **file:**
[source file](jobs.pxu#L1)

- **environ:**
DIGITAL_IO_LOOPBACK_GPIO

- **command:**
```
resource_wrapper.sh -- resource_digital_io_loopback_mapping_gpio.py
```

- **inverted loopback:**
The test writes 0 and 1 to the DO and expects the DI to read the same
value. Some boards invert the loop, for example a dry-contact DO wired to
a pulled-up DI: the DI reads 1 while the DO is open (0) and 0 while the DO
is closed (1). Add `:inverted` to such a pair. The mapping then reports
`INVERTED: true` (otherwise `INVERTED: false`), and
`ce-oem-digital-io/loopback_gpio_DO{DO}-DI{DI}` runs
`digital_io_loopback_test.py --inverted true`, which expects the DI to
read the inverse of the DO. The sysfs `active_low` attribute is not
changed. An entry without four non-empty fields, or with any other fifth
field, makes the mapping job fail.

[Back to top](#top)

### <a id='ce-oem-digital-io/loopback_mapping_serial'>ce-oem-digital-io/loopback_mapping_serial</a>
- **summary:**
Generates a digital I/O loopback ports mapping for digital I/O loopback test

- **description:**
```
A digital I/O loopback ports mapping. By giving a pair of digital I/O port on machnie to generates test jobs.
Usage of parameter:
    DIGITAL_IO_LOOPBACK_SERIAL=do_port:do_byte_pin:di_port:di_byte_pin do_port:do_byte_pin:di_port:di_byte_pin ...
e.g. DIGITAL_IO_LOOPBACK_SERIAL=1:2:1:6 2:3:2:7 3:4:3:8 4:5:4:9
```

- **file:**
[source file](jobs.pxu#L47)

- **environ:**
DIGITAL_IO_LOOPBACK_SERIAL

- **command:**
```
resource_wrapper.sh -- resource_digital_io_loopback_mapping_serial.sh
```
[Back to top](#top)
