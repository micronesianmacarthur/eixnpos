"""Read-only admin for the sales audit trails (docs/spec/README.md §7, spec §1).

Both trails are readable so a manager can investigate who opened or posted a session and what a
sale went through; neither is writable. Rows are written by the services only, and the models
refuse an update or delete even if someone reaches past the admin.

The transactional tables are deliberately not registered: every write to them belongs to a
service inside a transaction with the stock and credit movements it caused, and an admin form
that bypasses that would be a way to take money without moving the ledger.
"""

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import SaleAuditEntry, TradingSessionAuditEntry

admin.site.register(SaleAuditEntry, AuditAdmin)
admin.site.register(TradingSessionAuditEntry, AuditAdmin)
