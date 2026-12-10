import base64
import binascii
import secrets

PREFIX = b"instaflow-aesgcm-v1:"
NONCE_SIZE = 12


class InvalidToken(Exception):
    pass


class TokenVault:
    def __init__(self, keys, worker=False):
        try:
            self.keys = [base64.urlsafe_b64decode(key.strip()) for key in keys.split(",")]
        except (ValueError, binascii.Error):
            raise RuntimeError("Configure valid TOKEN_KEYS") from None
        if any(len(key) != 32 for key in self.keys):
            raise RuntimeError("Configure valid 256-bit TOKEN_KEYS")
        self.worker = worker

    async def encrypt(self, plaintext):
        nonce = secrets.token_bytes(NONCE_SIZE)
        sealed = await self.crypt("encrypt", self.keys[0], nonce, plaintext)
        return PREFIX + nonce + sealed

    async def decrypt(self, token):
        if not token.startswith(PREFIX):
            if not self.worker:
                # Existing self-hosted installations may still have Fernet tokens.
                from cryptography.fernet import Fernet, InvalidToken as FernetError, MultiFernet
                try:
                    return MultiFernet([Fernet(base64.urlsafe_b64encode(key)) for key in self.keys]).decrypt(token)
                except FernetError:
                    pass
            raise InvalidToken
        blob = token[len(PREFIX):]
        if len(blob) < NONCE_SIZE + 16:
            raise InvalidToken
        for key in self.keys:
            try:
                return await self.crypt("decrypt", key, blob[:NONCE_SIZE], blob[NONCE_SIZE:])
            except InvalidToken:
                continue
        raise InvalidToken

    async def crypt(self, operation, key, nonce, data):
        if self.worker:
            from js import Object, Uint8Array, crypto
            from pyodide.ffi import JsException, to_js

            def binary(value):
                return Uint8Array.new(to_js(list(value)))

            algorithm = to_js({"name": "AES-GCM", "iv": binary(nonce),
                               "additionalData": binary(PREFIX)}, dict_converter=Object.fromEntries)
            imported = await crypto.subtle.importKey("raw", binary(key), "AES-GCM", False, to_js([operation]))
            try:
                result = await getattr(crypto.subtle, operation)(algorithm, imported, binary(data))
            except JsException as error:
                if operation == "decrypt" and error.js_error.name == "OperationError":
                    raise InvalidToken from None
                raise
            return bytes(Uint8Array.new(result).to_py())

        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        try:
            return getattr(AESGCM(key), operation)(nonce, data, PREFIX)
        except InvalidTag:
            raise InvalidToken from None
