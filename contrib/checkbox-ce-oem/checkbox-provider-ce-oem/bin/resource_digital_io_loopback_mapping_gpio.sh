#!/usr/bin/env bash

awk '{
    split($0, record, " ")
    for (i in record) {
        split(record[i], data, ":")
        if (data[5] != "" && data[5] != "inverted") {
            printf "Unknown option \"%s\" in \"%s\"\n", data[5], record[i] > "/dev/stderr"
            exit 1
        }
        inverted = (data[5] == "inverted") ? "yes" : "no"
        printf "DO: %s\nDO_GPIO: %s\nDI: %s\nDI_GPIO: %s\nINVERTED: %s\n\n", data[1], data[2], data[3], data[4], inverted
    }
}' <<< "$DIGITAL_IO_LOOPBACK_GPIO"
