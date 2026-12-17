"""Merchant SDK. Obtain customer and order IDs from a verified server session."""

from urllib.parse import urlparse

import httpx

from parcelcut_sdk.codec import fingerprint
from parcelcut_sdk.identity import Challenge, Grant, Intent, Request, Retire, Scope, sign


def connection(url, *, context=True):
    parts = urlparse(url)
    if parts.scheme != "https" and not (
        parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")
    ):
        raise ValueError("use HTTPS outside loopback")
    if context is False or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("invalid connection")
    return httpx.Client(
        base_url=url, verify=context, trust_env=False, follow_redirects=False, timeout=8
    )


class Merchant:
    def __init__(self, client, roster, actor, key):
        self.client, self.roster, self.actor, self.key = client, roster, actor, key
        self.store = roster.members[actor].store

    def authorize(self, action, body):
        intent = Intent(store=self.store, actor=self.actor, action=action, digest=fingerprint(body))
        c = Challenge.model_validate(
            self.client.post("/v1/challenge", json=intent.model_dump()).raise_for_status().json()
        )
        if (
            c.deployment != self.roster.deployment
            or c.model_dump(include=set(Intent.model_fields)) != intent.model_dump()
        ):
            raise ValueError("challenge does not match intent")
        response = self.client.post(
            "/v1/exchange", json=sign(c, self.key).model_dump()
        ).raise_for_status()
        return Grant.model_validate(response.json())

    def call(self, action, body):
        grant = self.authorize(action, body)
        endpoint = "project" if action in ("status", "returns") else action
        response = self.client.post(
            "/v1/" + endpoint, json=body, headers={"Authorization": "Bearer " + grant.token}
        ).raise_for_status()
        if response.headers.get("X-Parcelcut-Revision") != self.roster.revision:
            raise ValueError("unexpected revision")
        return response.json()

    def project(self, purpose, customer, order_id, order):
        body = Request(
            store=self.store, purpose=purpose, customer_id=customer, order_id=order_id, order=order
        )
        return self.call(purpose, body.model_dump())

    def retire(self, member):
        return self.call("retire", Retire(store=self.store, member=member).model_dump())

    def read(self, action):
        return self.call(action, Scope(store=self.store).model_dump())
