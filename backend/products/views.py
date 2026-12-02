from decimal import Decimal
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from rest_framework import serializers, viewsets, permissions, decorators, response, status
from rest_framework.exceptions import PermissionDenied
from accounts.roles import has_manager_role
from suppliers.models import Supplier
from .models import Product, Category
from .pricing import price_from_cost

class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = '__all__'

class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.filter(active=True).order_by('name')
    serializer_class = CategorySerializer
    permission_classes = [permissions.IsAuthenticated]

#: Product fields that make a product a *pack*: configuring or changing them
#: requires manager-tier authority (R2.4) and freezes once the pair has history.
MAPPING_FIELDS = {'unit_product', 'units_per_pack'}

class ProductSerializer(serializers.ModelSerializer):
    quantity = serializers.IntegerField(read_only=True)
    is_low_stock = serializers.BooleanField(read_only=True)
    category_name = serializers.CharField(source='category.name', read_only=True, allow_null=True)
    sku = serializers.CharField(read_only=True)
    # ``cost`` (unit cost) and ``price`` (selling price) are *derived* for a
    # stock product — receiving maintains them, so a stock catalog request that
    # submits them is ignored (see ``to_internal_value``), exactly as when they
    # were declared ``read_only``. A *non-stock* product has no receiving flow,
    # so the catalog is the only place its pricing can come from: both fields
    # are writable through this API when the product is (or becomes) non-stock.
    # ``cost`` is optional and nullable — blank/absent means "no cost recorded"
    # (NULL), which is distinct from an explicit 0.00. ``price`` is always a
    # concrete amount: a blank/null selling price is stored as 0.00 (a free
    # item) rather than rejected.
    cost = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'),
        required=False, allow_null=True,
    )
    price = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'),
        required=False, allow_null=True,
    )
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(active=True), required=True, allow_null=False
    )
    # Read-only pack-mapping lookups for the UI chooser and the repack dialog.
    unit_product_sku = serializers.CharField(source='unit_product.sku', read_only=True, allow_null=True)
    unit_product_name = serializers.CharField(source='unit_product.name', read_only=True, allow_null=True)
    pack_parents = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = '__all__'
        # Catalog-only create/edit. Cost and price are writable only for a
        # non-stock product (there is no receiving flow to price it) and stay
        # derived/ignored for a stock product — see ``to_internal_value`` and
        # ``validate``. See docs/designs/catalog-receiving-fifo-design.md.
        read_only_fields = ('supplier',)

    def get_pack_parents(self, obj):
        # ``obj.pack_products`` is the set of pack parents (products whose
        # ``unit_product`` points at this product). Only active parents are shown
        # to the chooser; the backend still rejects inactive/non-stock at request
        # time (R4.9/R4.10).
        return [
            {
                'id': p.id,
                'sku': p.sku,
                'name': p.name,
                'units_per_pack': p.units_per_pack,
            }
            for p in obj.pack_products.filter(active=True)
        ]

    #: DRF's BooleanField truthy spellings, mirrored so the stock-type gate in
    #: ``to_internal_value`` sees the same answer the field will.
    _TRUTHY_VALUES = {'t', 'y', 'yes', 'true', 'on', '1'}

    def _proposed_non_stock(self, data):
        """The ``non_stock`` value this request results in.

        Falls back to the stored flag on a PATCH that does not submit it, so a
        partial update is priced against the product's current stock type.
        """
        if 'non_stock' in data:
            raw = data.get('non_stock')
            if isinstance(raw, str):
                return raw.strip().lower() in self._TRUTHY_VALUES
            return bool(raw)
        instance = self.instance
        return bool(instance.non_stock) if instance is not None else False

    def to_internal_value(self, data):
        """Resolve cost/price before field validation.

        * Stock product: drop both keys. Its pricing is derived by receiving, so
          a catalog request that submits it applies nothing — including a value
          that would not parse, which is exactly what the previous
          ``read_only`` declaration did.
        * Non-stock product: keep them; a blank input (``""``, how a form spells
          "leave this empty") means the same as null and is resolved in
          ``_validate_pricing`` (cost -> NULL, price -> 0.00).
        """
        data = data.copy() if hasattr(data, 'copy') else dict(data)

        blank_fields = set()
        if self._proposed_non_stock(data):
            for field in ('cost', 'price'):
                raw = data.get(field)
                if isinstance(raw, str) and not raw.strip():
                    blank_fields.add(field)
                    del data[field]
        else:
            for field in ('cost', 'price'):
                if field in data:
                    del data[field]

        attrs = super().to_internal_value(data)
        for field in blank_fields:
            attrs[field] = None
        return attrs

    def validate(self, attrs):
        """Validate the pack mapping, then the non-stock pricing inputs."""
        attrs = self._validate_pack_mapping(attrs)
        return self._validate_pricing(attrs)

    def _validate_pack_mapping(self, attrs):
        # Validate the *resulting* state, not just the submitted fields, so a
        # partial PATCH that touches one side of the pair is checked against the
        # other side's stored value.
        instance = self.instance
        proposed_unit = attrs.get('unit_product', instance.unit_product if instance else None)
        proposed_units = attrs.get('units_per_pack', instance.units_per_pack if instance else None)

        # 1. Both null → not a pack (valid). Exactly one null → error on the null one.
        if proposed_unit is None and proposed_units is None:
            return attrs
        if proposed_unit is None:
            raise serializers.ValidationError(
                {'unit_product': 'unit_product is required when units_per_pack is set.'}
            )
        if proposed_units is None:
            raise serializers.ValidationError(
                {'units_per_pack': 'units_per_pack is required when unit_product is set.'}
            )

        # 2. Ratio bounds. The DB CHECK enforces 2..1,000,000, but a field-level
        # error is more helpful for the API than an uncaught constraint failure.
        if not (2 <= proposed_units <= 1_000_000):
            raise serializers.ValidationError({
                'units_per_pack': 'units_per_pack must be between 2 and 1000000.',
            })

        # 3. No self-reference.
        if instance is not None and proposed_unit.pk == instance.pk:
            raise serializers.ValidationError({
                'unit_product': 'A product cannot be its own unit_product.',
            })

        # 4. No cycle: walking unit_product from the proposed child must not loop
        #    back to this product. Bounded so pre-existing bad data cannot hang.
        current = proposed_unit
        hops = 0
        while current is not None and hops < 50:
            hops += 1
            if instance is not None and current.pk == instance.pk:
                raise serializers.ValidationError({
                    'unit_product': 'This mapping would create a cycle.',
                })
            # Walk up one level: the proposed child's own unit_product, etc.
            current = Product.objects.filter(pk=current.unit_product_id).first()

        return attrs

    def _validate_pricing(self, attrs):
        """Validate the pricing a non-stock product may set through the catalog.

        Runs on the *resulting* stock type, so a PATCH that flips ``non_stock``
        is priced according to what the product becomes. Stock products never
        arrive here with ``cost``/``price``: ``to_internal_value`` dropped them.
        """
        instance = self.instance
        proposed_non_stock = attrs.get(
            'non_stock',
            instance.non_stock if instance is not None else False,
        )
        if not proposed_non_stock:
            return attrs

        # A blank unit cost on create means "no cost recorded" (NULL), which
        # cost reporting surfaces as missing. An explicit 0.00 is a genuinely
        # free unit and must stay distinguishable from NULL.
        if instance is None and 'cost' not in attrs:
            attrs['cost'] = None

        # A selling price is always concrete: a blank/null one is a free item
        # rather than an error (the API stays forgiving about blanks).
        if 'price' in attrs and attrs['price'] is None:
            attrs['price'] = Decimal('0')

        return attrs

    def update(self, instance, validated_data):
        product = super().update(instance, validated_data)
        # A stock price is derived from cost + margin, so changing the margin
        # must re-derive it without waiting for the next receive. A non-stock
        # product's selling price is explicit and authoritative: never
        # re-derive (or round) it from cost or margin.
        if 'markup_margin' in validated_data and not product.non_stock:
            derived_price = price_from_cost(product.cost, product.markup_margin)
            if product.price != derived_price:
                product.price = derived_price
                product.save(update_fields=['price'])
        return product


class ReceiveSerializer(serializers.Serializer):
    """Validate a stock receipt before any inventory mutation.

    A receipt is a transaction, not a catalog edit: it must say *which*
    supplier delivered the goods, *when*, at *what unit cost*, in *what
    quantity*, under *which document reference* and (optionally) under which
    supplier lot number. ``quantity`` must be a positive integer bounded to
    1_000_000 (rejecting non-numeric, negative, zero, huge and non-integral
    values would otherwise corrupt on_hand or overflow the SQLite INTEGER
    column). ``unit_cost`` is required because every received batch needs a
    cost basis for FIFO valuation; it must be a non-negative decimal with at
    most 12 significant digits and 2 fraction places (NaN, Infinity and absurd
    digit counts are rejected by DecimalField before any ORM work). ``supplier``
    is a required PK. ``received_at`` defaults to now and is stored on the
    Receipt and on the line/lot. ``price`` is an optional nullable selling
    price: when supplied it is stored verbatim on the receipt line and becomes
    the product's price; when omitted or null the price stays derived from the
    unit cost and the product's markup margin.
    """
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)
    unit_cost = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'),
    )
    price = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'),
        required=False, allow_null=True,
    )
    supplier = serializers.PrimaryKeyRelatedField(
        queryset=Supplier.objects.all(),
        error_messages={'does_not_exist': 'Supplier does not exist.'},
    )
    received_at = serializers.DateTimeField(required=False, allow_null=True)
    reference = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=128,
    )
    # Legacy alias kept for API compatibility with the pre-lot receive endpoint.
    source_reference = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=128,
    )
    lot_number = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64,
    )
    note = serializers.CharField(required=False, allow_blank=True, allow_null=True)

class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.prefetch_related('pack_products').all().order_by('sku')
    serializer_class = ProductSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        self._assert_mapping_allowed(request)
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        return self._guarded_mapping_update(request, super().update, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        return self._guarded_mapping_update(request, super().partial_update, *args, **kwargs)

    def _guarded_mapping_update(self, request, super_fn, *args, **kwargs):
        """Run a mapping-changing update atomically and under a row lock (S2/R4.18).

        ``_assert_mapping_not_frozen`` re-reads the product and consults repack
        history; if that happened on an unlocked read, a repack committing
        between the check and the save would change the mapping after the pair
        has history. Wrapping the check and the save in one ``transaction.atomic``
        and taking ``SELECT ... FOR UPDATE`` on the managed row closes the
        window, mirroring ``perform_repack``'s lock discipline. Updates that do
        not touch the mapping pass straight through.
        """
        if not any(key in request.data for key in MAPPING_FIELDS):
            return super_fn(request, *args, **kwargs)

        with transaction.atomic():
            self._assert_mapping_allowed(request)
            # Lock the row being edited before the history check, so no repack
            # (which takes FOR UPDATE on both members) can commit in between.
            instance = self.get_object()
            Product.objects.select_for_update().get(pk=instance.pk)
            self._assert_mapping_not_frozen(request)
            return super_fn(request, *args, **kwargs)

    def _assert_mapping_allowed(self, request):
        """R2.4: setting/changing the pack mapping is manager/admin-only.

        Runs *before* ``super()`` so a payload that mixes a mapping field with
        other, allowed product fields applies nothing at all (no partial apply)
        when a cashier submits it.
        """
        if any(key in request.data for key in MAPPING_FIELDS):
            if not has_manager_role(request.user):
                raise PermissionDenied(
                    'Only managers and admins can configure pack mappings.'
                )

    def _assert_mapping_not_frozen(self, request):
        """R4.18: freeze the mapping for a used pair once any Repack exists.

        AC-07 (and its QE encoding) treats a mapping write on EITHER member of a
        pair with history as ``mapping_in_use`` — including the child side, whose
        ``unit_product``/``units_per_pack`` are usually null. So the guard runs
        *before* serializer validation (so it takes precedence over a half-pair
        or range field-dict error) and freezes any product that participates in
        a Repack as source or target. Unrelated products stay editable (OQ-10).
        """
        mapping_present = any(key in request.data for key in MAPPING_FIELDS)
        if not mapping_present:
            return

        from inventory.models import Repack
        used = Repack.objects.filter(
            Q(source_product_id=self.get_object().pk)
            | Q(target_product_id=self.get_object().pk)
        ).exists()
        if used:
            raise serializers.ValidationError({
                'detail': 'This product participates in existing repack history '
                          'and its pack mapping cannot be changed.',
                'code': 'mapping_in_use',
            })

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return response.Response(
                {'detail': 'This product cannot be deleted because it is used in sales history.'},
                status=status.HTTP_409_CONFLICT,
            )

    @decorators.action(detail=True, methods=['post'])
    def receive(self, request, pk=None):
        product = self.get_object()
        if product.non_stock:
            return response.Response(
                {'detail': 'Non-stock products cannot receive stock.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = ReceiveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        qty = data['quantity']
        unit_cost = data['unit_cost']
        # Optional: a manager-typed selling price. ``None`` means "derive it".
        retail_price = data.get('price')
        supplier = data['supplier']
        note = data.get('note') or ''
        # A receipt's document number is its ``reference``. ``note`` remains a
        # fallback for older callers that only sent a note (the UI now sends
        # ``reference`` explicitly).
        reference = (
            (data.get('reference') or '').strip()
            or (data.get('source_reference') or '').strip()
            or note
        )
        lot_number = (data.get('lot_number') or '').strip()
        received_at = data.get('received_at') or timezone.now()

        from inventory.models import Receipt, ReceiptLine, StockMovement, CostLayer
        try:
            # Lock the product row, then record the receiving document (Receipt
            # header + one ReceiptLine per batch), the stock movement (which
            # applies quantity = quantity + qty atomically via F() inside the
            # same transaction) and the CostLayer lot. The lot carries the
            # received quantity as both ``quantity`` and ``remaining`` until a
            # stock issue consumes it. The received unit cost is the only cost
            # input; Product.cost and the derived Product.price follow from it.
            with transaction.atomic():
                product = Product.objects.select_for_update().get(pk=product.pk)
                receipt = Receipt.objects.create(
                    supplier=supplier,
                    operator=request.user,
                    received_at=received_at,
                    reference=reference,
                    note=note,
                )
                line = ReceiptLine.objects.create(
                    receipt=receipt,
                    product=product,
                    quantity=qty,
                    unit_cost=unit_cost,
                    retail_price=retail_price,
                    received_at=received_at,
                    lot_number=lot_number,
                )
                # A typed retail price wins and is persisted verbatim (0 and
                # values below cost included); without one the price stays
                # derived from the received cost + the product's margin.
                effective_price = (
                    retail_price
                    if retail_price is not None
                    else price_from_cost(unit_cost, product.markup_margin)
                )
                movement = StockMovement.objects.create(
                    product=product,
                    movement_type='receive',
                    quantity=qty,
                    reference=receipt.reference,
                    note=receipt.note,
                    adjusted_by=request.user,
                )
                layer = CostLayer.objects.create(
                    product=product,
                    quantity=qty,
                    unit_cost=unit_cost,
                    retail_price=effective_price,
                    received_at=received_at,
                    source_reference=receipt.reference,
                    receipt_line=line,
                )
                product.cost = unit_cost
                product.price = effective_price
                product.save(update_fields=['cost', 'price'])
                product.refresh_from_db(fields=['quantity'])
        except IntegrityError:
            return response.Response(
                {'detail': 'Stock changed concurrently; please retry.'},
                status=status.HTTP_409_CONFLICT,
            )
        return response.Response(
            {
                'receipt_id': receipt.id,
                'receipt_line_id': line.id,
                'movement_id': movement.id,
                'cost_layer_id': layer.id,
                'lot_identity': line.lot_identity,
                'lot_number': line.lot_number,
                'supplier_id': supplier.id,
                'reference': receipt.reference,
                'received_at': receipt.received_at,
                'unit_cost': str(unit_cost),
                'quantity': product.quantity,
                # The retail price is the value this receive just persisted: the
                # manager's typed price when the receipt carried one, otherwise
                # the price derived from unit cost + margin.
                'cost': str(product.cost),
                'price': str(product.price),
                'markup_margin': str(product.markup_margin),
            },
            status=status.HTTP_201_CREATED,
        )

    @decorators.action(detail=True, methods=['get'])
    def lots(self, request, pk=None):
        """Read-only receiving lots for a product, in FIFO order.

        Each row is one received batch: how much was received, how much is
        still on hand, its unit cost, when it was received, and the lot/batch
        identity (the supplier's lot number when recorded, otherwise the
        receipt line id).
        """
        product = self.get_object()
        from inventory.models import CostLayer

        layers = (
            CostLayer.objects.filter(product=product)
            .select_related('receipt_line__receipt__supplier')
            .order_by('received_at', 'id')
        )
        payload = []
        for layer in layers:
            line = layer.receipt_line
            receipt = line.receipt if line is not None else None
            payload.append(
                {
                    'id': layer.id,
                    'product': product.id,
                    'lot_number': line.lot_number if line is not None else '',
                    'lot_identity': (
                        line.lot_identity if line is not None else f'C{layer.id}'
                    ),
                    'quantity': layer.quantity,
                    'remaining': layer.remaining,
                    'unit_cost': str(layer.unit_cost),
                    'remaining_value': str(
                        (layer.unit_cost * layer.remaining).quantize(Decimal('0.01'))
                    ),
                    'received_at': layer.received_at,
                    'reference': layer.source_reference,
                    'receipt_id': receipt.id if receipt is not None else None,
                    'receipt_line_id': line.id if line is not None else None,
                    'supplier': receipt.supplier_id if receipt is not None else None,
                    'supplier_name': (
                        receipt.supplier.name if receipt is not None else None
                    ),
                }
            )
        return response.Response(payload)
