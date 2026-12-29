from pathlib import Path
import zlib

input_file = Path(
    r"D:\RocketLeagueMapmaking\Dummy\clod\rl-dummy-gen\rl-dummy-gen\encrypted\AkAudio.upk"
)

data = input_file.read_bytes()

chunks = [
    (0x124DD, 0x25B5, 0xCF73),
    (0x14A92, 0x0911, 0x238E),
    (0x153A3, 0x0914, 0x238E),
    (0x15CB7, 0x090D, 0x238E),
    (0x165C4, 0x0697, 0x2EB6),
    (0x16C5B, 0x0C52, 0x555F),
]

for i, (offset, size, expected) in enumerate(chunks):
    print(f"\n--- Chunk {i} ---")

    payload = data[offset + 24:offset + size]

    print("Payload size:", hex(len(payload)))
    print("First 16 bytes:", payload[:16].hex(" "))

    try:
        result = zlib.decompress(payload)

        print("ZLIB: SUCCESS")
        print("Decompressed size:", hex(len(result)))
        print("Expected size:", hex(expected))
        print("SIZE MATCH:", len(result) == expected)

    except zlib.error as e:
        print("ZLIB: FAILED")
        print("Error:", e)