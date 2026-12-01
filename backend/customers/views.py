from decimal import Decimal

from django.db import transaction as db_transaction
from rest_framework import serializers, viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.roles import has_admin_role, has_manager_role
from .models import Customer, PayOnAccount, LedgerEntry
from .services import (
    LedgerService,
    LedgerError,
    LedgerAuthorizationError,
    LedgerContentionError,
    can_override_credit,
    run_serialized,
)


class PayOnAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOnAccount
        fields = ['id', 'customer', 'amount', 'note', 'created_at']
        read_only_fields = ['id', 'created_at']


class LedgerEntrySerializer(serializers.ModelSerializer):
    operator_name = serializers.SerializerMethodField()

    class Meta:
        model = LedgerEntry
        fields = [
            'id', 'customer', 'amount', 'direction', 'entry_type', 'method',
            'running_balance', 'operator', 'operator_name', 'sale', 'approved',
            'reference', 'notes', 'created_at',
        ]
        read_only_fields = fields

    def get_operator_name(self, obj):
        """Return the operator's full name, or ``None`` for legacy rows.

        Legacy/backfilled entries have ``operator=None`` (there is no real
        owner to attribute); using ``CharField(source='operator.get_full_name')``
        would make DRF *skip* the key entirely for those rows, which hides the
        field from clients. A ``SerializerMethodField`` keeps the key present
        (value ``None``) so the response shape is stable.
        """
        if obj.operator is None:
            return None
        return obj.operator.get_full_name() or obj.operator.get_username()


class CustomerSerializer(serializers.ModelSerializer):
    """Customer record including the on-account charging controls.

    ``balance`` is derived from the append-only ledger (``LedgerService``) and
    stays read-only: it is returned by the API but never accepted on write, so a
    customer can no longer be created already in debt.

    The two policy fields are manager/admin-writable (the viewset gates writes
    to manager-tier authority):

    * ``allow_on_account_charge`` — may this customer be invoiced on account.
    * ``on_account_limit`` — numeric ceiling; non-negative, required when
      charging is allowed, and ignored/cleared to zero when it is not.
    """

    class Meta:
        model = Customer
        fields = [
            'id', 'name', 'phone', 'balance',
            'allow_on_account_charge', 'on_account_limit',
            'notes', 'created_at', 'updated_at',
        ]
        read_only_fields = ['balance']

    def validate(self, attrs):
        instance = self.instance
        # Resolve the resulting state so partial PATCHes are validated against
        # what the customer will actually hold after the write.
        if 'allow_on_account_charge' in attrs:
            allowed = attrs['allow_on_account_charge']
        elif instance is not None:
            allowed = instance.allow_on_account_charge
        else:
            allowed = False

        if 'on_account_limit' in attrs:
            limit = attrs['on_account_limit']
        elif instance is not None:
            limit = instance.on_account_limit
        else:
            limit = None

        if limit is not None and limit < Decimal('0'):
            raise serializers.ValidationError({
                'on_account_limit': ['On account limit cannot be negative.'],
            })

        if not allowed:
            # Charging disabled: any supplied limit is ignored and the stored
            # value cleared, so "limit but no permission" cannot be persisted.
            attrs['on_account_limit'] = Decimal('0')
        elif limit is None:
            raise serializers.ValidationError({
                'on_account_limit': [
                    'On account limit is required when on-account charging is allowed.'
                ],
            })

        return attrs


class CustomerViewSet(viewsets.ModelViewSet):
    queryset = Customer.objects.all()
    serializer_class = CustomerSerializer
    permission_classes = [IsAuthenticated]

    def _assert_manager(self):
        """Require manager-tier authority for customer create/update.

        Managers (``role='manager'``) and admins (``role='admin'``) may create
        customers and set the on-account policy fields; cashiers and any other
        role get 403. Balance is never directly writable through the API (it is
        read-only in the serializer and every real change routes through
        ``LedgerService``).
        """
        if not has_manager_role(self.request.user):
            raise PermissionDenied(
                'Managing customers (create/update) and setting the '
                'on-account controls requires manager or admin authority.'
            )

    def _assert_admin(self):
        """Require admin-tier authority; used for destructive customer writes.

        Deleting a customer stays admin-only. Widening create/update to managers
        must not also hand managers the ability to remove customer records.
        """
        if not has_admin_role(self.request.user):
            raise PermissionDenied(
                'Deleting a customer requires admin authority.'
            )

    def perform_create(self, serializer):
        self._assert_manager()
        serializer.save()

    def perform_update(self, serializer):
        self._assert_manager()
        serializer.save()

    def destroy(self, request, *args, **kwargs):
        self._assert_admin()
        customer = self.get_object()
        if customer.ledger_entries.exists():
            return Response(
                {'detail': 'Cannot delete a customer with ledger history; '
                           'the audit trail must be preserved.'},
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['get'], url_path='transactions')
    def transactions(self, request, pk=None):
        customer = self.get_object()
        from sales.models import Sale
        sales = Sale.objects.filter(customer=customer).order_by('-created_at')
        from django.utils import timezone
        data = {
            'sales': [{'id': s.id, 'number': s.number, 'total': str(s.total), 'status': s.status, 'created_at': s.created_at} for s in sales],
            'pay_on_account': PayOnAccountSerializer(customer.payments.all(), many=True).data,
            'ledger': LedgerEntrySerializer(customer.ledger_entries.all(), many=True).data,
        }
        return Response(data)

    @action(detail=True, methods=['post'])
    def pay_on_account(self, request, pk=None):
        customer = self.get_object()
        amount = request.data.get('amount')
        note = request.data.get('note', '')
        # Honour the payment method the client actually used, defaulting to cash.
        method = request.data.get('method') or 'cash'

        # Quantize the payment amount once at the request boundary (ROUND_HALF_UP,
        # matching LedgerService.coerce_amount) so the legacy PayOnAccount row and
        # the ledger entry record the identical Decimal — DecimalField storage
        # would otherwise apply ROUND_HALF_EVEN to an unquantized 3-decimal input
        # and the two records would diverge.
        try:
            amount = LedgerService.coerce_amount(amount)
        except LedgerError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            # ``approved`` is precomputed from real override authority so a
            # non-privileged caller can never self-grant a negative balance.
            approved = can_override_credit(request.user)

            def _record_payment():
                with db_transaction.atomic():
                    LedgerService.record_pay_down_account(
                        customer, amount, operator=request.user,
                        method=method, approved=approved, note=note,
                    )
                    # Transitional vestige retained so the legacy ``pay_on_account``
                    # channel and UI keep working during the deprecation window (the
                    # ledger entry above is the authoritative record of the payment).
                    PayOnAccount.objects.create(
                        customer=customer, amount=amount, note=note,
                    )

            # Serialise the pay-down: this atomic block is the write boundary on
            # sqlite, so a concurrent pay-down retries serially instead of
            # surfacing ``database is locked`` as a 500.
            run_serialized(_record_payment)
        except LedgerContentionError:
            # A concurrent writer holds the balance lock and did not release it
            # within the retry window — answer a clean, retryable 503 rather
            # than an unhandled 500.
            return Response(
                {'detail': 'The account balance is being updated by another '
                           'request right now; please retry the payment.',
                 'retryable': True},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
                headers={'Retry-After': '1'},
            )
        except LedgerAuthorizationError:
            return Response({'detail': 'not authorized to approve a negative balance'},
                            status=status.HTTP_403_FORBIDDEN)
        except LedgerError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        customer.refresh_from_db()
        return Response(CustomerSerializer(customer).data)
