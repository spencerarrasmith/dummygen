
from pathlib import Path
import struct

data = Path(
    r"D:\RocketLeagueMapmaking\Dummy\clod\rl-dummy-gen\rl-dummy-gen\decrypted\AkAudio_decrypted.upk"
).read_bytes()

pos = 0

for i in range(10):
    length = struct.unpack_from("<i", data, pos)[0]
    pos += 4

    if length > 0:
        name = data[pos:pos + length - 1].decode("ascii")
        pos += length

    elif length < 0:
        count = -length
        name = data[pos:pos + (count - 1) * 2].decode("utf-16-le")
        pos += count * 2

    else:
        name = ""

    flags = struct.unpack_from("<Q", data, pos)[0]
    pos += 8

    print(f"{i}: {name} | Flags: {flags:016X}")
