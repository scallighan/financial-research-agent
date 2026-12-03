from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from uuid import UUID

import httpx
import jwt
import msal
from azure.identity import ManagedIdentityCredential
from fastapi import HTTPException

from .config import Settings


@dataclass(frozen=True)
class Principal:
    owner: str
    token: str = field(repr=False)


class Identity:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.issuer = f"https://login.microsoftonline.com/{settings.azure_tenant_id}/v2.0"
        self.keys = jwt.PyJWKClient(
            f"https://login.microsoftonline.com/{settings.azure_tenant_id}/discovery/v2.0/keys",
            cache_keys=True,
            timeout=15,
        )
        self.credential = ManagedIdentityCredential(client_id=settings.azure_client_id)
        self.http = httpx.Client(timeout=20)
        self.app = msal.ConfidentialClientApplication(
            settings.api_client_id,
            authority=f"https://login.microsoftonline.com/{settings.azure_tenant_id}",
            client_credential={"client_assertion": self.assertion},
            http_client=self.http,
        )

    def assertion(self) -> str:
        return self.credential.get_token("api://AzureADTokenExchange/.default").token

    def validate(self, token: str) -> Principal:
        try:
            key = self.keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.settings.api_client_id,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "aud", "iss", "tid", "oid", "scp", "azp"]},
            )
            if (
                claims["tid"] != self.settings.azure_tenant_id
                or claims["azp"] != self.settings.browser_client_id
                or "access_as_user" not in claims["scp"].split()
            ):
                raise jwt.InvalidTokenError("Unexpected caller.")
            owner = f"{UUID(claims['tid'])}:{UUID(claims['oid'])}"
        except jwt.PyJWKClientConnectionError as error:
            raise HTTPException(503, "Entra signing keys are unavailable.") from error
        except (jwt.PyJWTError, ValueError, TypeError, AttributeError) as error:
            raise HTTPException(
                401,
                "A valid delegated sign-in is required.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from error
        return Principal(owner, token)

    async def foundry_token(self, principal: Principal) -> str:
        result = await asyncio.to_thread(
            self.app.acquire_token_on_behalf_of,
            principal.token,
            scopes=["https://ai.azure.com/.default"],
        )
        token = result.get("access_token")
        if not isinstance(token, str) or not token:
            raise HTTPException(403, "Foundry delegated consent or access is missing. Sign in after consent.")
        return token

    def close(self) -> None:
        self.http.close()
        self.credential.close()
