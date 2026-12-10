import hashlib
import secrets
import sys
from getpass import getpass

if sys.argv[1:] == ["--worker"]:
    password = secrets.token_urlsafe(32)
    print("Admin password (save privately):", password)
    print("ADMIN_PASSWORD_HASH:", "sha256:" + hashlib.sha256(password.encode()).hexdigest())
    raise SystemExit

password = getpass("Admin password (at least 16 characters): ")
if len(password) < 16:
    raise SystemExit("Choose a longer password.")
salt = secrets.token_bytes(16)
value = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 << 20)
print(f"{salt.hex()}:{value.hex()}")
