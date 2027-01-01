"""Synthetic prior-vote evidence. The verifier has public keys only."""

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from aidmesh.common.canonical import canonical_bytes


class PriorVotes:
    def __init__(self, k, f):
        self.private = [Ed25519PrivateKey.generate() for _ in range(k)]
        self.members = {j: x.public_key() for j, x in enumerate(self.private)}
        self.f = f
        self.denied = set()
        self.audit = []

    def sign(self, j, scope, prior, t):
        body = dict(domain="prior-vote", member=j, scope=scope, prior=prior, issued=t)
        return body, self.private[j].sign(canonical_bytes(body))

    def veto(self, scope, now, deadline, messages):
        valid = set()
        for body, sig in messages:
            j = body["member"]
            if (
                j not in self.members
                or body["scope"] != scope
                or body["domain"] != "prior-vote"
                or not body["prior"]
                or body["prior"] == scope[-1]
                or not now <= body["issued"] <= deadline
            ):
                continue
            try:
                self.members[j].verify(sig, canonical_bytes(body))
            except (ValueError, InvalidSignature):
                continue
            valid.add(j)
        if len(valid) > self.f:
            self.denied.add(scope)
        return scope in self.denied

    def evaluate(self, scope, now, deadline, prior):
        notices = [self.sign(j, scope, v, now) for j, v in prior]
        block = self.veto(scope, now, deadline, notices)
        self.audit.append(
            (
                scope[1],
                now,
                len(notices),
                sum(len(canonical_bytes(b)) + len(s) for b, s in notices),
                block,
            )
        )
        return block
