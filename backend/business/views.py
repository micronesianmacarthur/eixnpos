from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import serializers

from accounts.permissions import IsManagerOrAdmin
from .models import BusinessInfo
from .services import (
    DEFAULT_ON_ACCOUNT_LIMIT_KEY,
    DEFAULT_TARGET_MARGIN_PERCENT_KEY,
    get_default_on_account_limit,
    get_default_target_margin_percent,
    normalize_timezone,
    set_default_on_account_limit,
    set_default_target_margin_percent,
)


class BusinessInfoSerializer(serializers.ModelSerializer):
    # Declared explicitly (rather than left to the ModelSerializer default) so
    # whitespace is NOT trimmed before validation: a whitespace-only value must
    # be rejected instead of silently becoming the blank/UTC state. Leading and
    # trailing spaces around a real IANA name are trimmed by normalize_timezone.
    timezone = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=50,
        trim_whitespace=False,
    )

    class Meta:
        model = BusinessInfo
        fields = [
            'company_name',
            'phone',
            'email',
            'address',
            'website',
            'backup_path',
            'timezone',
        ]

    def validate_timezone(self, value):
        try:
            return normalize_timezone(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))


@api_view(['GET', 'POST', 'PATCH'])
@permission_classes([IsAuthenticated])
def business_view(request):
    if request.method != 'GET' and not IsManagerOrAdmin().has_permission(request, view=None):
        raise PermissionDenied(IsManagerOrAdmin.message)
    bi = BusinessInfo.get()
    if request.method == 'GET':
        return Response(BusinessInfoSerializer(bi).data)
    ser = BusinessInfoSerializer(bi, data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    ser.save()
    return Response(ser.data)


def _pricing_settings_payload(value):
    """Render the margin as a JSON number (15 rather than "15.00")."""
    number = int(value) if value == value.to_integral_value() else float(value)
    return {DEFAULT_TARGET_MARGIN_PERCENT_KEY: number}


@api_view(['GET', 'PATCH', 'PUT'])
@permission_classes([IsAuthenticated])
def pricing_settings_view(request):
    """Read or update the store-wide pricing defaults.

    GET is available to every authenticated role (the product form needs the
    margin for cashiers too); changing a setting is manager/admin-only, matching
    the rest of the settings surface.
    """
    if request.method != 'GET' and not IsManagerOrAdmin().has_permission(request, view=None):
        raise PermissionDenied(IsManagerOrAdmin.message)

    if request.method == 'GET':
        return Response(_pricing_settings_payload(get_default_target_margin_percent()))

    data = request.data
    if not hasattr(data, 'keys'):
        raise ValidationError({'detail': 'Request body must be a JSON object.'})
    unknown = sorted(set(data.keys()) - {DEFAULT_TARGET_MARGIN_PERCENT_KEY})
    if unknown:
        raise ValidationError({
            'detail': 'Unknown setting(s): {}.'.format(', '.join(unknown)),
        })
    if DEFAULT_TARGET_MARGIN_PERCENT_KEY not in data:
        raise ValidationError({
            DEFAULT_TARGET_MARGIN_PERCENT_KEY: ['This field is required.'],
        })

    try:
        value = set_default_target_margin_percent(data[DEFAULT_TARGET_MARGIN_PERCENT_KEY])
    except ValueError as exc:
        raise ValidationError({DEFAULT_TARGET_MARGIN_PERCENT_KEY: [str(exc)]})
    return Response(_pricing_settings_payload(value))


def _customer_settings_payload(value):
    """Render the On Account Limit as a JSON number (500 rather than "500.00")."""
    number = int(value) if value == value.to_integral_value() else float(value)
    return {DEFAULT_ON_ACCOUNT_LIMIT_KEY: number}


@api_view(['GET', 'PATCH', 'PUT'])
@permission_classes([IsAuthenticated])
def customer_settings_view(request):
    """Read or update the store-wide customer defaults.

    GET is available to every authenticated role (the New Customer form needs
    the default On Account Limit for cashiers too); changing a setting is
    manager/admin-only, matching the rest of the settings surface.
    """
    if request.method != 'GET' and not IsManagerOrAdmin().has_permission(request, view=None):
        raise PermissionDenied(IsManagerOrAdmin.message)

    if request.method == 'GET':
        return Response(_customer_settings_payload(get_default_on_account_limit()))

    data = request.data
    if not hasattr(data, 'keys'):
        raise ValidationError({'detail': 'Request body must be a JSON object.'})
    unknown = sorted(set(data.keys()) - {DEFAULT_ON_ACCOUNT_LIMIT_KEY})
    if unknown:
        raise ValidationError({
            'detail': 'Unknown setting(s): {}.'.format(', '.join(unknown)),
        })
    if DEFAULT_ON_ACCOUNT_LIMIT_KEY not in data:
        raise ValidationError({
            DEFAULT_ON_ACCOUNT_LIMIT_KEY: ['This field is required.'],
        })

    try:
        value = set_default_on_account_limit(data[DEFAULT_ON_ACCOUNT_LIMIT_KEY])
    except ValueError as exc:
        raise ValidationError({DEFAULT_ON_ACCOUNT_LIMIT_KEY: [str(exc)]})
    return Response(_customer_settings_payload(value))

