#!/usr/bin/env python3
"""Pack a linked CH582F app into the resident loader's one-way UART frames.

This is an offline packer, not a programmer. A qualified sender must pace each
frame, authorize resident update mode, and never treat sent bytes as an ACK.
"""

import argparse
import hashlib
from pathlib import Path
import struct
import sys
import zlib

CHUNK = 128
CODE_FLASH = 448 * 1024


def frame(opcode: int, image_id: int, payload: bytes) -> bytes:
    raw = struct.pack('<4sBBHI', b'AKBL', 1, opcode, len(payload), image_id) + payload
    raw += struct.pack('<I', zlib.crc32(raw))
    # All protocol frames are shorter than a 254-byte COBS run.
    return b'\0' + b''.join(bytes([len(run) + 1]) + run for run in raw.split(b'\0')) + b'\0'


def frames(image: bytes, image_id: int, slot_size: int):
    if not 0 < len(image) <= slot_size <= CODE_FLASH:
        raise ValueError('image must be nonempty and fit the declared CH582F application slot')
    if not 0 < image_id <= 0xFFFFFFFF:
        raise ValueError('image ID must be a nonzero uint32')
    yield frame(1, image_id, struct.pack('<II', len(image), zlib.crc32(image)))
    for offset in range(0, len(image), CHUNK):
        yield frame(2, image_id, struct.pack('<I', offset) + image[offset:offset + CHUNK])
    yield frame(3, image_id, b'')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path, help='raw binary linked for the resident loader app slot, not a WCH ISP image')
    parser.add_argument('--slot-size', type=lambda s: int(s, 0), required=True,
                        help='qualified linker-defined slot size in bytes (decimal or 0x-prefixed)')
    parser.add_argument('--image-id', type=lambda s: int(s, 0), help='default: first SHA-256 word, little-endian')
    parser.add_argument('-o', '--output', type=Path, help='new frame file; default stdout')
    args = parser.parse_args()
    try:
        if not 0 < args.slot_size <= CODE_FLASH:
            raise ValueError('invalid CH582F application slot size')
        with args.app.open('rb') as app:
            image = app.read(args.slot_size + 1)
        digest = hashlib.sha256(image).digest()
        image_id = args.image_id if args.image_id is not None else (int.from_bytes(digest[:4], 'little') or 1)
        packed = b''.join(frames(image, image_id, args.slot_size))
        if args.output:
            with args.output.open('xb') as stream:
                stream.write(packed)
        else:
            sys.stdout.buffer.write(packed)
        print(f'packed {len(image)} app bytes, id=0x{image_id:08x}, SHA-256={digest.hex()}; not flashed', file=sys.stderr)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
