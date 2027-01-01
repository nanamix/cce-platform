"""Local Desktop vault and optional FIDO2 recovery."""

import base64
import json
import os
import secrets
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

KEY_HEADER = b"CCE-FIDO2-v1\n"


def uses_key(root):
    path = root / "keys.enc"
    if not path.exists():
        return False
    with path.open("rb") as stream:
        return stream.read(len(KEY_HEADER)) == KEY_HEADER


def protect_blob(blob, pin, backup):
    from scripts.security_key import authenticate_key

    salt = secrets.token_bytes(32)
    credential, output = authenticate_key(None, salt, pin)
    wrapped = Fernet(base64.urlsafe_b64encode(output)).encrypt(blob)
    recovery = Fernet(backup).encrypt(blob)
    return (
        KEY_HEADER
        + json.dumps(
            {
                "credential": credential.hex(),
                "salt": salt.hex(),
                "wrapped": wrapped.decode(),
                "recovery": recovery.decode(),
            }
        ).encode()
    )


def open_blob(blob, pin, recovery):
    try:
        data = json.loads(blob[len(KEY_HEADER) :])
        if recovery is not None:
            return Fernet(recovery).decrypt(data["recovery"].encode())
        credential = bytes.fromhex(data["credential"])
        salt = bytes.fromhex(data["salt"])
        wrapped = data["wrapped"].encode()
    except (KeyError, TypeError, ValueError, AttributeError, InvalidToken):
        raise ValueError("복구 코드와 keys.enc를 확인하세요.") from None
    from scripts.security_key import authenticate_key

    _, output = authenticate_key(credential, salt, pin)
    try:
        return Fernet(base64.urlsafe_b64encode(output)).decrypt(wrapped)
    except InvalidToken:
        raise ValueError("등록된 보안키와 keys.enc를 확인하세요.") from None


def unlock(root, phrase, *, pin=None, enroll=None, recovery=None):
    vault = root / "keys.enc"
    existing = vault.exists()
    if not existing and any(root.iterdir()):
        raise ValueError("keys.enc가 없습니다. 백업을 복구하세요.")
    blob = vault.read_bytes() if existing else secrets.token_bytes(16)
    protected = blob.startswith(KEY_HEADER)
    if protected:
        blob = open_blob(blob, pin, recovery)
    elif recovery is not None:
        raise ValueError("보안키가 등록되지 않았습니다.")
    key = Scrypt(salt=blob[:16], length=32, n=2**16, r=8, p=1).derive(phrase.encode())
    cipher = Fernet(base64.urlsafe_b64encode(key))
    if existing:
        try:
            keys = cipher.decrypt(blob[16:])
        except InvalidToken:
            raise ValueError(
                "잠금 암호가 틀리거나 keys.enc가 손상되었습니다."
            ) from None
    else:
        keys = b" ".join(Fernet.generate_key() for _ in range(3))
        blob += cipher.encrypt(keys)
    if enroll is not None and not protected:
        blob = protect_blob(blob, pin, enroll)
    if not existing or (enroll is not None and not protected) or recovery is not None:
        with tempfile.TemporaryDirectory(dir=root.parent) as folder:
            pending = Path(folder) / "keys.enc"
            with pending.open("xb") as stream:
                pending.chmod(0o600)
                stream.write(blob)
                stream.flush()
                os.fsync(stream.fileno())
            if not existing and vault.exists():
                raise ValueError("데이터 폴더를 다시 확인하세요.")
            pending.replace(vault)
    return keys.decode().split()
