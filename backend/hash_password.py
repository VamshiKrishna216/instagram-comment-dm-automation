import hashlib
import secrets
from getpass import getpass

password = getpass("Admin password (at least 16 characters): ")
if len(password) < 16:
    raise SystemExit("Choose a longer password.")
salt = secrets.token_bytes(16)
value = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 << 20)
print(f"{salt.hex()}:{value.hex()}")
