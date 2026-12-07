"""Models for the test-only audit app (see `apps.py`)."""

from django.db import models

from eixnpos.core.audit import AuditBase


class Widget(models.Model):
    """The audited subject: a throwaway table, not a shop concept."""

    name = models.CharField(max_length=50)

    def __str__(self) -> str:
        return self.name


class WidgetAuditEntry(AuditBase):
    """A concrete audit table: the subject FK is declared here, as core.md §5 requires."""

    subject = models.ForeignKey(Widget, on_delete=models.PROTECT, related_name="audit_entries")
