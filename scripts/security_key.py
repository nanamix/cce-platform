"""Local USB FIDO2 vault protection. No remote service."""

import secrets
from contextlib import ExitStack

from fido2.client import (
    DefaultClientDataCollector,
    Fido2Client,
    PinRequiredError,
    UserInteraction,
)
from fido2.hid import CtapHidDevice
from fido2.server import Fido2Server, reject_cross_origin
from fido2.webauthn import (
    AttestedCredentialData,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntity,
    UserVerificationRequirement,
)

RP = "cce-platform.invalid"
ORIGIN = "https://" + RP


class SecurityKeyError(Exception):
    pass


def authenticate_key(credential, salt, pin):
    class Interaction(UserInteraction):
        def request_pin(self, permissions, rp_id):
            return pin or None

    try:
        with ExitStack() as stack:
            devices = []
            for device in CtapHidDevice.list_devices():
                stack.callback(device.close)
                devices.append(device)
            if len(devices) != 1:
                raise SecurityKeyError(
                    "TrustKey 등 USB FIDO2 보안키를 한 개만 연결하세요."
                )
            client = Fido2Client(
                devices[0], DefaultClientDataCollector(ORIGIN), Interaction()
            )
            if "hmac-secret" not in client.info.extensions:
                raise SecurityKeyError(
                    "이 보안키는 FIDO2 hmac-secret 기능을 지원하지 않습니다."
                )
            return derive(client, credential, salt)
    except PinRequiredError:
        raise ValueError("보안키의 FIDO2 PIN을 입력하세요.") from None
    except SecurityKeyError as error:
        raise ValueError(str(error)) from None
    except Exception:
        raise ValueError(
            "보안키 인증 실패. 연결·터치·PIN을 확인하세요. PIN을 반복해서 추측하지 마세요."
        ) from None


def derive(client, credential, salt):
    server = Fido2Server(
        PublicKeyCredentialRpEntity(id=RP, name="CCE Platform Desktop"),
        verify_origin=lambda value: value == ORIGIN,
        verify_top_origin=reject_cross_origin,
        timeout=60000,
    )
    verification = UserVerificationRequirement.REQUIRED
    if credential is None:
        options, state = server.register_begin(
            PublicKeyCredentialUserEntity(id=secrets.token_bytes(32), name="Desktop"),
            user_verification=verification,
            extensions={"prf": {}},
        )
        registration = client.make_credential(options.public_key)
        key = server.register_complete(state, registration).credential_data
    else:
        key = AttestedCredentialData(credential)
    options, state = server.authenticate_begin(
        [key],
        user_verification=verification,
        extensions={"prf": {"eval": {"first": salt}}},
    )
    response = client.get_assertion(options.public_key).get_response(0)
    server.authenticate_complete(state, [key], response)
    output = response.client_extension_results.prf.results.first
    if not isinstance(output, bytes) or len(output) != 32:
        raise SecurityKeyError("보안키의 PRF 응답을 확인할 수 없습니다.")
    return bytes(key), output
