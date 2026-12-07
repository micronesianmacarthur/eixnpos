"""Server-side idempotency keys for state-changing requests (spec/README §6).

Every state-changing POST accepts an ``Idempotency-Key``. The table is
``(scope, key) -> (status, result_ref, created_at)``; a replay returns the stored result, and a
key reused with a different body is a ``409``. Scopes are ``<app>.<operation>`` and live beside
the service that owns the operation, so a typo cannot silently share a key space.

The key is claimed and completed inside the caller's transaction. That is the whole mechanism:
a duplicate request blocks on the unique ``(scope, key)`` index until the first transaction
commits, then reads the completed row and replays its ``result_ref``. If the first request
fails, its transaction — claim included — rolls back, so the operator can correct the form and
retry with the same key.

``fingerprint`` is an HMAC of the actor and request body under ``SECRET_KEY``: it lets the
server tell "the same submission again" from "a different submission reusing a key" without
ever storing a credential the body might contain.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any, ClassVar

from django.conf import settings
from django.db import IntegrityError, models, transaction
from rest_framework import status
from rest_framework.exceptions import ValidationError

from eixnpos.core.errors import BusinessRule

#: Rows are only ever visible once their request committed, so this is the only stored status.
STATUS_COMPLETED = "completed"

IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
MAX_KEY_LENGTH = 128


class IdempotencyKey(models.Model):
    """One completed submission, addressable by its scope and client-generated key.

    The kernel owns this table because every feature app consumes it (spec/README §6); the
    result reference is the Django label and primary key of the record the submission produced
    (``"users.User:12"``), so a replay re-reads the record instead of trusting a cached body.
    """

    scope = models.CharField(max_length=64, help_text="`<app>.<operation>`, e.g. `users.create`.")
    key = models.CharField(max_length=MAX_KEY_LENGTH, help_text="The request's Idempotency-Key.")
    fingerprint = models.CharField(
        max_length=64,
        help_text="HMAC of the actor and body; distinguishes a replay from a reused key.",
    )
    status = models.CharField(max_length=16, default=STATUS_COMPLETED)
    result_ref = models.CharField(
        max_length=200,
        blank=True,
        help_text="`<app_label>.<Model>:<pk>` of the record the first submission produced.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["scope", "key"],
                name="core_idempotency_scope_key_uq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.scope}:{self.key}"


def fingerprint(*, actor: Any, payload: Mapping[str, Any]) -> str:
    """An HMAC of the actor and request body, stable across retries of the same request.

    Sorted JSON plus ``SECRET_KEY`` keeps the digest deterministic and keeps a low-entropy
    secret in the body (a 4-digit PIN, say) from being brute-forced out of the table.
    """
    actor_id = getattr(actor, "pk", actor)
    body = json.dumps(
        {"actor": actor_id, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"), body.encode("utf-8"), hashlib.sha256
    ).hexdigest()


class Guard:
    """The claim handed to the caller by :func:`guard`."""

    def __init__(self, record: IdempotencyKey, *, replayed: bool):
        self._record = record
        self.replayed = replayed
        self._completed = replayed

    def result(self, model: type[models.Model]) -> models.Model:
        """The record the first submission produced (a replay only)."""
        label, separator, pk = self._record.result_ref.partition(":")
        if separator != ":" or label != model._meta.label:
            raise RuntimeError(
                f"idempotency key {self._record.scope}:{self._record.key} holds "
                f"{self._record.result_ref!r}, not a {model._meta.label} reference"
            )
        return model._default_manager.get(pk=pk)

    def complete(self, instance: models.Model) -> None:
        """Point the claim at the record this submission created or changed."""
        if self.replayed:
            raise RuntimeError("a replayed idempotency key cannot be completed again")
        self._record.result_ref = f"{instance._meta.label}:{instance.pk}"
        self._record.save(update_fields=["result_ref"])
        self._completed = True


@contextmanager
def guard(scope: str, key: str, *, fingerprint: str) -> Iterator[Guard]:
    """Claim ``(scope, key)`` for the caller's transaction and yield the guard.

    The claim and the work it protects commit together: a failing submission leaves no key
    behind, and a duplicate that arrives mid-flight waits on the unique index and then replays.
    """
    key = _clean_key(key)
    with transaction.atomic():
        record, replayed = _claim(scope, key, fingerprint)
        claim = Guard(record, replayed=replayed)
        yield claim
        if not claim._completed:
            raise RuntimeError(
                f"idempotency key {scope}:{key} was claimed but never completed; "
                "call guard.complete(instance) before leaving the block"
            )


def _claim(scope: str, key: str, fingerprint: str) -> tuple[IdempotencyKey, bool]:
    """Insert the claim, or read the one a concurrent request already committed."""
    try:
        with transaction.atomic():
            record = IdempotencyKey.objects.create(
                scope=scope,
                key=key,
                fingerprint=fingerprint,
                status=STATUS_COMPLETED,
            )
    except IntegrityError:
        # The other transaction committed its claim (and therefore its result) before this
        # insert could take the unique index; read it under a lock and replay the result.
        record = IdempotencyKey.objects.select_for_update().get(scope=scope, key=key)
        if not hmac.compare_digest(record.fingerprint, fingerprint):
            raise _key_reused() from None
        return record, True
    return record, False


def _clean_key(key: Any) -> str:
    key = "" if key is None else str(key).strip()
    if not key:
        raise ValidationError({"idempotency_key": ["An Idempotency-Key is required."]})
    if len(key) > MAX_KEY_LENGTH:
        raise ValidationError(
            {
                "idempotency_key": [
                    f"An Idempotency-Key must be {MAX_KEY_LENGTH} characters or fewer."
                ]
            }
        )
    return key


def _key_reused() -> BusinessRule:
    return BusinessRule(
        IDEMPOTENCY_KEY_REUSED,
        "This request was already submitted with different details. Reload and retry.",
        status_code=status.HTTP_409_CONFLICT,
    )


__all__ = ["Guard", "IdempotencyKey", "fingerprint", "guard"]
