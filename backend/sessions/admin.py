from django.contrib import admin

from .models import Register, Session
from accounts.admin_base import RoleAwareModelAdmin


@admin.register(Register)
class RegisterAdmin(RoleAwareModelAdmin):
    list_display = ['name', 'identifier', 'business']
    search_fields = ['name', 'identifier']
    ordering = ['name']


@admin.register(Session)
class SessionAdmin(RoleAwareModelAdmin):
    list_display = ['cashier', 'register', 'business_day', 'status', 'opened_at', 'closed_at', 'closed_by', 'sales_total', 'variance']
    list_filter = ['status', 'business_day']
    search_fields = ['notes', 'register__name', 'cashier__username']
    ordering = ['-opened_at']
    # Lifecycle fields are owned by the close endpoint: it flips status, stamps
    # closed_at and records closed_by in the same transaction that files the
    # immutable Z-report snapshot. Editing them from the admin change form would
    # let a session be "closed" without a snapshot (or reopened) with no audit.
    readonly_fields = ['status', 'closed_at', 'closed_by']
