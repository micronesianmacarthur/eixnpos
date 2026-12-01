from django import forms
from django.contrib import admin

from .models import Customer, PayOnAccount
from accounts.admin_base import RoleAwareModelAdmin


class CustomerAdminForm(forms.ModelForm):
    """Admin form for the on-account controls.

    The coupled rule (disabled -> no stored limit, never negative) lives in
    ``Customer.clean``; ``ModelForm._post_clean`` runs model validation, so the
    form and direct ``full_clean`` callers cannot persist
    ``allow_on_account_charge=False`` with a non-zero limit.
    """

    class Meta:
        model = Customer
        fields = ['name', 'phone', 'allow_on_account_charge', 'on_account_limit', 'notes']


@admin.register(Customer)
class CustomerAdmin(RoleAwareModelAdmin):
    form = CustomerAdminForm
    list_display = ['name', 'phone', 'balance', 'allow_on_account_charge', 'on_account_limit', 'created_at', 'updated_at']
    list_filter = ['allow_on_account_charge']
    search_fields = ['name', 'phone', 'notes']
    ordering = ['-created_at']
    # ``balance`` is derived from the append-only ledger. It must not be edited
    # directly in the admin form (a bare save would desync balance from the
    # ledger with no LedgerEntry). Balance corrections are done through the
    # ledger (LedgerService adjustment entries), not by editing this field.
    readonly_fields = ['balance']


@admin.register(PayOnAccount)
class PayOnAccountAdmin(RoleAwareModelAdmin):
    list_display = ['customer', 'amount', 'created_at']
    list_filter = ['created_at']
    search_fields = ['note', 'customer__name']
    ordering = ['-created_at']
