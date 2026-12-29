
import base64
from pathlib import Path
from Crypto.Cipher import AES

# Input package
input_file = Path(
    r"D:\RocketLeagueMapmaking\Dummy\clod\rl-dummy-gen\rl-dummy-gen\encrypted\AkAudio.upk"
)

# Toga-Files metadata
name_offset = 0x14D
header_size = 0x124DD
encrypted_size = header_size - name_offset

# AES-256 key
key_b64 = "x99rEyUqzHFHu1HJitfjS3/lALd/pfqyk+LyTmsX53k="
key = base64.b64decode(key_b64)

# Read package
data = input_file.read_bytes()

print("File size:", hex(len(data)))
print("Key length:", len(key))
print("Encrypted region:", hex(encrypted_size))

# Extract encrypted header
encrypted = data[name_offset:header_size]

if len(encrypted) != encrypted_size:
    raise ValueError("Encrypted header is truncated")

if len(encrypted) % 16 != 0:
    raise ValueError("Encrypted header is not AES block aligned")

# Decrypt using AES-256 ECB
cipher = AES.new(key, AES.MODE_ECB)
decrypted = cipher.decrypt(encrypted)

# Inspect first Unreal FString
string_length = int.from_bytes(decrypted[:4], "little", signed=True)

print("First FString length:", string_length)

if 0 < string_length < 256:
    first_name = decrypted[4:4 + string_length - 1].decode("ascii")
    print("First name:", first_name)

# Save decrypted header
output_file = Path(
    r"D:\RocketLeagueMapmaking\Dummy\clod\rl-dummy-gen\rl-dummy-gen\decrypted\AkAudio_decrypted.upk"
)
output_file.write_bytes(decrypted)

print("Saved:", output_file)
