#!/bin/sh
# Compile and run the existing sender/receiver cores together on the host.
set -eu
cd "$(dirname "$0")/../.."
bin=$(mktemp "${TMPDIR:-/tmp}/pebble-hid-faults.XXXXXX")
trap 'rm -f "$bin"' EXIT HUP INT TERM
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -pedantic \
    -I firmware/pebble-s3/include -I firmware/ch58x-hid/include \
    hardware/sim/hid-faults.c firmware/pebble-s3/src/pebble.c \
    firmware/pebble-s3/src/button.c firmware/ch58x-hid/src/pebble_hid.c -o "$bin"
"$bin"
