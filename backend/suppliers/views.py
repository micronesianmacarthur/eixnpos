from django.db import IntegrityError, transaction
from django.db.models.functions import Lower
from rest_framework import serializers, viewsets, permissions
from .models import Supplier

#: Message shared by the serializer field check and the DB-race fallback so a
#: duplicate name always reads the same to the inline supplier modal.
DUPLICATE_NAME_ERROR = 'A supplier with this name already exists.'


class SupplierSerializer(serializers.ModelSerializer):
    """Validate a supplier record (the inline create modal submits ``name`` only).

    ``name`` is the only required field. It is trimmed and rejected when blank,
    so a name of ``"   "`` cannot become a nameless supplier, and it is checked
    case-insensitively for uniqueness against the stored rows (the model has the
    matching functional unique index for the concurrent-create race).
    """

    name = serializers.CharField(
        max_length=200,
        error_messages={
            'required': 'Supplier name is required.',
            'blank': 'Supplier name is required.',
            'max_length': 'Supplier name must be 200 characters or fewer.',
        },
    )

    class Meta:
        model = Supplier
        fields = '__all__'

    def validate_name(self, value):
        name = value.strip()
        if not name:
            raise serializers.ValidationError('Supplier name is required.')
        duplicates = Supplier.objects.annotate(lower_name=Lower('name')).filter(
            lower_name=name.lower()
        )
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError(DUPLICATE_NAME_ERROR)
        return name


class SupplierViewSet(viewsets.ModelViewSet):
    queryset = Supplier.objects.all().order_by('name')
    serializer_class = SupplierSerializer
    permission_classes = [permissions.IsAuthenticated]

    def perform_create(self, serializer):
        # ``validate_name`` catches the ordinary duplicate; this catches the
        # case where two creates race past the check and one hits the unique
        # index. The inner atomic block keeps the outer request transaction
        # usable after the IntegrityError.
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            # Same list shape a field-level ``validate_name`` error produces, so
            # the client parses both paths identically.
            raise serializers.ValidationError({'name': [DUPLICATE_NAME_ERROR]})

    def perform_update(self, serializer):
        # Renaming an existing supplier must not collide with another one; a
        # case-only rename of the same record is allowed (validate_name excludes
        # the instance itself).
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise serializers.ValidationError({'name': [DUPLICATE_NAME_ERROR]})
