from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from financial_research.auth import Identity
from financial_research.config import Settings


@pytest.mark.parametrize("mutation", [{}, {"aud": "wrong"}, {"azp": "wrong"}, {"scp": "other"}])
def test_only_expected_delegated_callers_are_accepted(mutation):
    tenant, api, browser, user = (str(uuid4()) for _ in range(4))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    identity = Identity.__new__(Identity)
    identity.settings = Settings(
        demo_mode=True,
        azure_tenant_id=tenant,
        api_client_id=api,
        browser_client_id=browser,
    )
    identity.issuer = f"https://login.microsoftonline.com/{tenant}/v2.0"
    identity.keys = Mock(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key()),
    )
    claims = {
        "iss": identity.issuer,
        "aud": api,
        "tid": tenant,
        "oid": user,
        "azp": browser,
        "scp": "access_as_user",
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=10),
    } | mutation
    token = jwt.encode(claims, key, algorithm="RS256")
    if mutation:
        with pytest.raises(HTTPException) as error:
            identity.validate(token)
        assert error.value.status_code == 401
    else:
        assert identity.validate(token).owner == f"{tenant}:{user}"
