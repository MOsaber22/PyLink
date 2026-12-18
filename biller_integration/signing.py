import hashlib
import hmac


def signature(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def request_signature(secret: str, method: str, path: str, body: bytes) -> str:
    return signature(secret, f"{method}\n{path}\n".encode() + body)
