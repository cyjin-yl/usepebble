#!/bin/sh
# Check the Python sender's binary framing by booting it in the C flash fixture.
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d "${TMPDIR:-/tmp}/pebble-ch-packer.XXXXXX")
trap 'rm -rf "$work"' EXIT HUP INT TERM
py=${PYTHON:-python3}
make -s -C firmware/ch58x-hid BUILD_DIR="$work/build" "$work/build/test_bootloader"
"$py" - "$work" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
(p / 'app.bin').write_bytes(bytes(range(256)) * 2 + b'\0\x01\xff\0\x80')
PY
"$py" firmware/ch58x-hid/pack_update.py "$work/app.bin" --slot-size 1536 \
    --image-id 0x8e17f20a -o "$work/app.frames"
result=$("$work/build/test_bootloader" --stream "$work/app.frames")
expected=$("$py" - "$work/app.bin" <<'PY'
from pathlib import Path
import sys
import zlib
b = Path(sys.argv[1]).read_bytes()
print(f'stream committed: image_id=0x8e17f20a size={len(b)} crc32=0x{zlib.crc32(b):08x}')
PY
)
[ "$result" = "$expected" ]
printf '%s\n' "$result"
"$py" - "$work" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
# Remove the final delimiter: FINISH cannot be delivered to the C state machine.
(p / 'partial.frames').write_bytes((p / 'app.frames').read_bytes()[:-1])
PY
if "$work/build/test_bootloader" --stream "$work/partial.frames"; then
    echo 'Unexpected boot of a partially transmitted image' >&2
    exit 1
fi
if "$py" firmware/ch58x-hid/pack_update.py "$work/app.bin" --slot-size 516 > /dev/null 2> "$work/oversize.log"; then
    echo 'Oversize image was packed' >&2
    exit 1
fi
printf '%s\n' 'CH packer: full stream committed; missing FINISH delimiter and oversize image rejected'
