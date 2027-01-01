"""Synthetic credentials only. Never access USB during tests."""

import hashlib
import secrets
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from scripts.desktop_vault import unlock, uses_key


def test_optional_key_and_recovery(tmp_path):
    pytest.importorskip("fido2")
    phrase = "한글" + secrets.token_urlsafe(24)
    keys = unlock(tmp_path, phrase)
    vault = tmp_path / "keys.enc"
    original = vault.read_bytes()
    backup = Fernet.generate_key()
    with (
        patch("scripts.security_key.CtapHidDevice.list_devices", return_value=[]),
        pytest.raises(ValueError, match="한 개"),
    ):
        unlock(tmp_path, phrase, enroll=backup)
    assert vault.read_bytes() == original
    with patch("scripts.security_key.authenticate_key") as key:
        key.return_value = (secrets.token_bytes(40), secrets.token_bytes(32))
        assert unlock(tmp_path, phrase, enroll=backup) == keys
        assert uses_key(tmp_path)
        protected = vault.read_bytes()
        assert original not in protected and backup not in protected
        assert unlock(tmp_path, phrase) == keys
        key.return_value = (secrets.token_bytes(40), secrets.token_bytes(32))
        with pytest.raises(ValueError):
            unlock(tmp_path, phrase)
        with pytest.raises(ValueError):
            unlock(tmp_path, phrase, recovery=Fernet.generate_key())
        with pytest.raises(ValueError):
            unlock(tmp_path, phrase + "!", recovery=backup)
        assert vault.read_bytes() == protected
        assert unlock(tmp_path, phrase, recovery=backup) == keys
        assert vault.read_bytes() == original and not uses_key(tmp_path)


def test_signed_usb_responses():
    pytest.importorskip("fido2")
    from fido2 import webauthn as wa
    from fido2.cose import ES256
    from fido2.ctap2.extensions import (
        AuthenticatorExtensionsPRFOutputs,
        AuthenticatorExtensionsPRFValues,
    )

    from scripts.security_key import ORIGIN, RP, derive

    private = ec.generate_private_key(ec.SECP256R1())
    credential = wa.AttestedCredentialData.create(
        bytes(16),
        secrets.token_bytes(32),
        ES256.from_cryptography_key(private.public_key()),
    )
    flags = wa.AuthenticatorData.FLAG
    rp_hash = hashlib.sha256(RP.encode()).digest()
    salt = secrets.token_bytes(32)
    output = secrets.token_bytes(32)
    client = MagicMock()

    def register(options):
        assert "prf" in options.extensions
        data = wa.CollectedClientData.create(
            "webauthn.create", options.challenge, ORIGIN
        )
        auth = wa.AuthenticatorData.create(
            rp_hash, flags.UP | flags.UV | flags.AT, 0, credential
        )
        return wa.RegistrationResponse(
            raw_id=credential.credential_id,
            response=wa.AuthenticatorAttestationResponse(
                client_data=data,
                attestation_object=wa.AttestationObject.create("none", auth, {}),
            ),
        )

    def sign(options):
        assert options.extensions["prf"]["eval"]["first"] == salt
        data = wa.CollectedClientData.create("webauthn.get", options.challenge, ORIGIN)
        auth = wa.AuthenticatorData.create(rp_hash, flags.UP | flags.UV, 1)
        signature = private.sign(auth + data.hash, ec.ECDSA(hashes.SHA256()))
        result = MagicMock()
        result.get_response.return_value = wa.AuthenticationResponse(
            raw_id=credential.credential_id,
            response=wa.AuthenticatorAssertionResponse(
                client_data=data, authenticator_data=auth, signature=signature
            ),
            client_extension_results=wa.AuthenticationExtensionsClientOutputs(
                {
                    "prf": AuthenticatorExtensionsPRFOutputs(
                        results=AuthenticatorExtensionsPRFValues(output)
                    )
                }
            ),
        )
        return result

    client.make_credential.side_effect = register
    client.get_assertion.side_effect = sign
    saved, first = derive(client, None, salt)
    assert first == output and derive(client, saved, salt) == (saved, output)
    private = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(ValueError):
        derive(client, saved, salt)
