import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { apiFetch, ApiError } from './api';
import { useAuth } from './authContext';
import { formatDateTime } from './datetime';
import { resolveMappingPayload } from './productMappingPayload';
import { formatCents, parseOptionalMoney, toCents } from './retailPrice';
import {
  DEFAULT_TARGET_MARGIN_PERCENT,
  targetMarginFromSettings,
} from './pricingSettings';
import './ProductPage.css';

interface Product {
  id: number;
  name: string;
  sku: string | null;
  category: number | null;
  category_name: string | null;
  description: string;
  /** Derived for stock products; a catalog input (null = not recorded) for non-stock. */
  cost: string | null;
  /** Derived for stock products; an explicit input for non-stock. */
  price: string;
  markup_margin: string;
  min_stock: number;
  active: boolean;
  created_at: string;
  updated_at: string;
  quantity: number;
  is_low_stock: boolean;
  non_stock: boolean;
  unit_product: number | null;
  units_per_pack: number | null;
  unit_product_sku: string | null;
  unit_product_name: string | null;
}

interface StockMovement {
  id: number;
  product: number;
  product_name: string;
  movement_type: 'sale' | 'receive' | 'damage' | 'adjustment' | 'repack_out' | 'repack_in';
  quantity: number;
  reference: string;
  note: string;
  created_at: string;
}

interface ProductForm {
  name: string;
  sku: string;
  category: string;
  description: string;
  /**
   * Non-stock pricing inputs. Both stay as typed text so the operator sees
   * exactly what they entered; blank cost means "no cost recorded" and blank
   * price means "free" ($0.00) when the payload is built.
   */
  cost: string;
  price: string;
  markup_margin: string;
  min_stock: string;
  active: boolean;
  non_stock: boolean;
  unit_product: string;
  units_per_pack: string;
}

const EMPTY_FORM: ProductForm = {
  name: '',
  sku: '',
  category: '',
  description: '',
  // Only rendered for non-stock products. A new non-stock item starts blank on
  // cost (optional) and at $0.00 on price (a free item until priced).
  cost: '',
  price: '0.00',
  // A new product has no margin of its own yet: the field is filled from the
  // store-wide default in Settings once that request resolves (see
  // `defaultMarginPercent` below).
  markup_margin: '',
  min_stock: '0',
  active: true,
  non_stock: false,
  unit_product: '',
  units_per_pack: '',
};

function toNumber(value: string | number | null | undefined): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
}

const TYPE_LABELS: Record<StockMovement['movement_type'], string> = {
  sale: 'Sale',
  receive: 'Receive',
  damage: 'Damage',
  adjustment: 'Adjustment',
  repack_out: 'Repack out',
  repack_in: 'Repack in',
};

const TYPE_BADGES: Record<StockMovement['movement_type'], string> = {
  sale: 'mm-badge--info',
  receive: 'mm-badge--success',
  damage: 'mm-badge--danger',
  adjustment: 'mm-badge--warning',
  repack_out: 'mm-badge--danger',
  repack_in: 'mm-badge--success',
};

function normalizeList<T>(data: T[] | { results: T[] }): T[] {
  return Array.isArray(data) ? data : data.results;
}

export default function ProductPage() {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const { me } = useAuth();
  const isManagerOrAdmin = me ? (me.user.role === 'manager' || me.user.role === 'admin') : false;

  const isEdit = id !== undefined;
  const productId = isEdit ? parseInt(id, 10) : null;

  const [categories, setCategories] = useState<{ id: number; name: string; active?: boolean }[]>([]);
  const [products, setProducts] = useState<Product[]>([]);

  const [categoryModalOpen, setCategoryModalOpen] = useState(false);
  const [categoryName, setCategoryName] = useState('');
  const [categorySaving, setCategorySaving] = useState(false);
  const [categoryError, setCategoryError] = useState('');

  const [movements, setMovements] = useState<StockMovement[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [movementLoading, setMovementLoading] = useState(false);
  const [movementError, setMovementError] = useState('');
  const [error, setError] = useState('');

  const [form, setForm] = useState<ProductForm>(EMPTY_FORM);
  /**
   * Store-wide default margin from Settings → Pricing, or `null` until the
   * request resolves. It seeds the create form's margin input; the input is
   * always the value the product is saved with.
   */
  const [defaultMarginPercent, setDefaultMarginPercent] = useState<
    number | null
  >(null);
  const [marginLoading, setMarginLoading] = useState(true);
  /** Set as soon as the user edits the margin, so a late load cannot clobber it. */
  const marginTouchedRef = useRef(false);

  const loadPricingSettings = useCallback(async () => {
    let resolved = DEFAULT_TARGET_MARGIN_PERCENT;
    try {
      const data = await apiFetch<{ default_target_margin_percent?: unknown }>(
        '/api/settings/pricing/',
      );
      resolved = targetMarginFromSettings(data);
    } catch {
      // Pricing settings are advisory. If the request fails (or the backend
      // predates the endpoint) use the documented fallback rather than
      // blocking the product form.
    }
    setDefaultMarginPercent(resolved);
    setMarginLoading(false);
  }, []);

  const loadCategories = useCallback(async () => {
    try {
      const data = await apiFetch<{ id: number; name: string; active?: boolean }[] | { results: { id: number; name: string; active?: boolean }[] }>('/api/categories/');
      const list = Array.isArray(data) ? data : data.results;
      setCategories(list.filter((c) => c.active !== false));
    } catch {
      // non-fatal
    }
  }, []);

  const loadProducts = useCallback(async () => {
    try {
      const data = await apiFetch<Product[] | { results: Product[] }>('/api/products/');
      const list = Array.isArray(data) ? data : data.results;
      setProducts(list);
    } catch {
      // non-fatal
    }
  }, []);

  const loadProduct = useCallback(async () => {
    if (!isEdit || !productId) return;
    try {
      const product = await apiFetch<Product>(`/api/products/${productId}/`);
      setForm({
        name: product.name,
        sku: product.sku || '',
        category: product.category ? String(product.category) : '',
        description: product.description,
        // A non-stock cost may be null ("not recorded"); price is always numeric.
        cost: product.cost === null || product.cost === undefined ? '' : String(product.cost),
        price: product.price === null || product.price === undefined ? '0.00' : String(product.price),
        markup_margin: product.markup_margin || '10',
        min_stock: String(product.min_stock),
        active: product.active,
        non_stock: product.non_stock,
        unit_product: product.unit_product ? String(product.unit_product) : '',
        units_per_pack: product.units_per_pack ? String(product.units_per_pack) : '',
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load product');
    } finally {
      setLoading(false);
    }
  }, [isEdit, productId]);

  const loadMovements = useCallback(async () => {
    if (!isEdit || !productId) return;
    setMovementLoading(true);
    setMovementError('');
    try {
      const data = await apiFetch<StockMovement[] | { results: StockMovement[] }>(
        `/api/inventory/?product=${productId}`
      );
      setMovements(normalizeList(data));
    } catch (err) {
      setMovementError(err instanceof ApiError ? err.message : 'Failed to load stock movements');
    } finally {
      setMovementLoading(false);
    }
  }, [isEdit, productId]);

  useEffect(() => {
    Promise.all([
      loadCategories(),
      loadProduct(),
      loadPricingSettings(),
    ]);
  }, [loadCategories, loadProduct, loadPricingSettings]);

  useEffect(() => {
    if (isManagerOrAdmin) {
      void loadProducts();
    }
  }, [isManagerOrAdmin, loadProducts]);

  useEffect(() => {
    if (!isEdit) {
      setLoading(false);
    }
  }, [isEdit]);

  // Seed a new product's margin from the configured default once it arrives.
  // Never runs in edit mode (the saved product margin wins) and never touches
  // a value the user has already typed.
  useEffect(() => {
    if (defaultMarginPercent === null || isEdit || marginTouchedRef.current) {
      return;
    }
    setForm((prev) =>
      prev.markup_margin.trim() === ''
        ? { ...prev, markup_margin: String(defaultMarginPercent) }
        : prev,
    );
  }, [defaultMarginPercent, isEdit]);

  useEffect(() => {
    if (isEdit && productId) {
      loadMovements();
    }
  }, [isEdit, productId, loadMovements]);

  const handleChange = (field: keyof ProductForm, value: string | boolean) => {
    if (field === 'markup_margin') {
      // Once the user has touched the margin, the settings default must never
      // replace it, even if the response lands later.
      marginTouchedRef.current = true;
    }
    setForm((prev) => ({ ...prev, [field]: value }));
  };

  // Non-stock pricing inputs are validated on every render from what is typed
  // (the parse result is derived, not stored), so the inline message always
  // matches the current value and blocks submit from validateForm below.
  const costParse = parseOptionalMoney(form.cost, 'unit cost');
  const priceParse = parseOptionalMoney(form.price, 'selling price');
  const costError = form.non_stock && !costParse.ok ? costParse.error : '';
  const priceError = form.non_stock && !priceParse.ok ? priceParse.error : '';

  /**
   * Show a valid amount as 2dp currency once the operator leaves the field, so
   * the input matches what is submitted. Invalid text is left untouched so the
   * inline error keeps pointing at it; blank stays blank (cost = not recorded,
   * price = $0.00, as the hint explains).
   */
  const normalizeMoneyField = (field: 'cost' | 'price') => {
    if (form[field].trim() === '') return;
    const cents = toCents(form[field]);
    if (cents === null) return;
    const formatted = formatCents(cents);
    if (formatted !== form[field]) {
      handleChange(field, formatted);
    }
  };

  const openCategoryModal = () => {
    setCategoryName('');
    setCategoryError('');
    setCategoryModalOpen(true);
  };

  const closeCategoryModal = () => {
    if (categorySaving) return;
    setCategoryModalOpen(false);
  };

  const handleCategoryCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = categoryName.trim();
    if (!name) {
      setCategoryError('Name is required.');
      return;
    }
    setCategorySaving(true);
    setCategoryError('');
    try {
      const created = await apiFetch<{ id: number; name: string }>('/api/categories/', {
        method: 'POST',
        body: JSON.stringify({ name }),
      });
      setCategories((prev) => [...prev, created].sort((a, b) => a.name.localeCompare(b.name)));
      handleChange('category', String(created.id));
      setCategoryModalOpen(false);
    } catch (err) {
      if (err instanceof ApiError && err.data && typeof err.data === 'object') {
        const data = err.data as Record<string, unknown>;
        const first = Object.values(data).flat().find((v) => typeof v === 'string');
        setCategoryError(typeof first === 'string' ? first : err.message);
      } else {
        setCategoryError(err instanceof ApiError ? err.message : 'Failed to create category');
      }
    } finally {
      setCategorySaving(false);
    }
  };

  const validateForm = (): string | null => {
    if (!form.name.trim()) return 'Name is required.';
    if (costError || priceError) {
      return 'Fix the highlighted pricing fields before saving.';
    }
    if (toNumber(form.min_stock) < 0) return 'Min stock cannot be negative.';
    // Pack mapping is optional: both fields empty means a standard product.
    // Only the manager/admin form renders the mapping fields, so only those
    // users are held to the both-or-neither rule when they do set one.
    if (isManagerOrAdmin) {
      const hasUnit = form.unit_product.trim() !== '';
      const hasUnits = form.units_per_pack.trim() !== '';
      if (hasUnit !== hasUnits) {
        return 'Pack mapping requires both a unit product and units per pack (or neither).';
      }
      if (hasUnit) {
        const units = parseInt(form.units_per_pack, 10);
        if (!Number.isInteger(units) || units < 2 || units > 1_000_000) {
          return 'Units per pack must be a whole number between 2 and 1,000,000.';
        }
      }
    }
    return null;
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const validationError = validateForm();
    if (validationError) {
      setError(validationError);
      return;
    }

    setSaving(true);
    setError('');

    const payload: Record<string, unknown> = {
      name: form.name.trim(),
      category: form.category ? parseInt(form.category, 10) : null,
      description: form.description.trim(),
      markup_margin:
        form.markup_margin.trim() ||
        String(defaultMarginPercent ?? DEFAULT_TARGET_MARGIN_PERCENT),
      min_stock: parseInt(form.min_stock, 10) || 0,
      active: form.active,
      non_stock: form.non_stock,
    };
    // Pack mapping is manager/admin-only in the UI; send it only when the
    // current user is allowed to set it (the API still enforces this). When an
    // existing pack mapping is cleared ("— Not a pack —"), PATCH semantics
    // would keep the old value unless we send an explicit null, so send
    // nulls for a cleared mapping instead of omitting the keys (S3 / R1.1).
    resolveMappingPayload(payload, form, isManagerOrAdmin);

    // Non-stock pricing is a catalog input: send it only for non-stock products
    // so stock products keep their derived, read-only cost/price contract.
    // Currency is normalized to 2dp; a blank cost is an explicit null ("not
    // recorded") while a blank selling price is a free item ($0.00).
    if (form.non_stock) {
      const costCents = toCents(form.cost);
      payload.cost = costCents === null ? null : formatCents(costCents);
      payload.price = formatCents(toCents(form.price) ?? 0n);
    }

    try {
      if (isEdit && productId) {
        await apiFetch<Product>(`/api/products/${productId}/`, {
          method: 'PATCH',
          body: JSON.stringify(payload),
        });
        navigate('/inventory', { replace: true });
      } else {
        await apiFetch<Product>('/api/products/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        navigate('/inventory', { replace: true });
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to save product');
    } finally {
      setSaving(false);
    }
  };

  const handleCancel = () => {
    navigate('/inventory');
  };

  const handleDelete = async () => {
    if (!isEdit || !productId) return;
    const confirmed = window.confirm(
      'Delete this product? This cannot be undone.'
    );
    if (!confirmed) return;

    setSaving(true);
    setError('');
    try {
      await apiFetch(`/api/products/${productId}/`, { method: 'DELETE' });
      navigate('/inventory', { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to delete product');
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="mm-page">
        <div className="mm-loading">
          <span className="mm-spinner" aria-hidden="true" />
          Loading...
        </div>
      </div>
    );
  }

  const formFields = (
    <>
      <section className="form-section">
        <h2 className="mm-card-title">Basic info</h2>

        <label className="mm-field">
          <span className="mm-label">
            Name <span className="required" aria-hidden="true">*</span>
          </span>
          <input
            type="text"
            className="mm-input"
            value={form.name}
            onChange={(e) => handleChange('name', e.target.value)}
            required
            autoFocus
            maxLength={200}
            placeholder="Product name"
          />
        </label>

        <div className="mm-field">
          <span className="mm-label">
            Category <span className="required" aria-hidden="true">*</span>
          </span>
          <div className="field-row" style={{ gridTemplateColumns: '1fr auto', gap: '0.5rem' }}>
            <select
              className="mm-select"
              value={form.category}
              onChange={(e) => handleChange('category', e.target.value)}
              aria-label="Category"
              required
            >
              <option value="">— Select category —</option>
              {categories.map((category) => (
                <option key={category.id} value={String(category.id)}>
                  {category.name}
                </option>
              ))}
            </select>
            <button type="button" className="mm-btn mm-btn--ghost" onClick={openCategoryModal} aria-label="Create category">
              +
            </button>
          </div>
        </div>

        {isEdit && form.sku && (
          <label className="mm-field">
            <span className="mm-label">SKU</span>
            <input type="text" className="mm-input" value={form.sku} readOnly />
          </label>
        )}


        {!form.non_stock && (
          <p className="mm-muted small">
            Supplier, unit cost and retail price are recorded when stock is
            received, not on the catalog record.
          </p>
        )}
      </section>

      {form.non_stock ? (
        <section className="form-section non-stock-pricing">
          <h2 className="mm-card-title">Pricing</h2>

          <div className="field-row">
            <div className="mm-field">
              <label className="mm-label" htmlFor="product-unit-cost">
                Unit Cost
              </label>
              <div className="money-input">
                <span className="money-input-prefix" aria-hidden="true">$</span>
                <input
                  id="product-unit-cost"
                  className="mm-input money-input-control"
                  type="number"
                  inputMode="decimal"
                  step="0.01"
                  min="0"
                  value={form.cost}
                  onChange={(e) => handleChange('cost', e.target.value)}
                  onBlur={() => normalizeMoneyField('cost')}
                  placeholder="0.00"
                  aria-invalid={costError ? true : undefined}
                  aria-describedby={
                    costError
                      ? 'product-unit-cost-hint product-unit-cost-error'
                      : 'product-unit-cost-hint'
                  }
                />
              </div>
              <span className="mm-hint" id="product-unit-cost-hint">
                Optional. Leave blank when there is no cost to record; enter 0 for
                a zero-cost fee.
              </span>
              {costError && (
                <span
                  className="mm-error-text"
                  id="product-unit-cost-error"
                  role="alert"
                >
                  {costError}
                </span>
              )}
            </div>

            <div className="mm-field">
              <label className="mm-label" htmlFor="product-selling-price">
                Selling Price
              </label>
              <div className="money-input">
                <span className="money-input-prefix" aria-hidden="true">$</span>
                <input
                  id="product-selling-price"
                  className="mm-input money-input-control"
                  type="number"
                  inputMode="decimal"
                  step="0.01"
                  min="0"
                  value={form.price}
                  onChange={(e) => handleChange('price', e.target.value)}
                  onBlur={() => normalizeMoneyField('price')}
                  placeholder="0.00"
                  aria-invalid={priceError ? true : undefined}
                  aria-describedby={
                    priceError
                      ? 'product-selling-price-hint product-selling-price-error'
                      : 'product-selling-price-hint'
                  }
                />
              </div>
              <span className="mm-hint" id="product-selling-price-hint">
                The price charged to the customer. Blank saves as $0.00.
              </span>
              {priceError && (
                <span
                  className="mm-error-text"
                  id="product-selling-price-error"
                  role="alert"
                >
                  {priceError}
                </span>
              )}
            </div>
          </div>

          <p className="mm-hint">
            Price is set directly, not derived from cost — for zero markup, enter
            the same amount as unit cost (add a separate product for a service
            fee).
          </p>
        </section>
      ) : (
        <section className="form-section">
          <h2 className="mm-card-title">Margin &amp; stock</h2>

          <div className="field-row">
            <label className="mm-field">
              <span className="mm-label">Markup margin (%)</span>
              <input
                type="number"
                className="mm-input"
                step="0.01"
                min="0"
                value={form.markup_margin}
                onChange={(e) => handleChange('markup_margin', e.target.value)}
                aria-label="Markup margin (%)"
                placeholder={marginLoading ? 'Loading default…' : undefined}
              />
            </label>

            <label className="mm-field">
              <span className="mm-label">
                Min stock <span className="required" aria-hidden="true">*</span>
              </span>
              <input
                type="number"
                className="mm-input"
                step="1"
                min="0"
                value={form.min_stock}
                onChange={(e) => handleChange('min_stock', e.target.value)}
                aria-label="Min stock"
                required
              />
            </label>
          </div>
        </section>
      )}

      {isManagerOrAdmin && (
        <section className="form-section">
          <h2 className="mm-card-title">Pack mapping</h2>
          <p className="mm-muted small">
            Optional. Set both fields to define this product as a pack that
            converts into a unit product, or leave both blank to create a
            standard product. When set, <em>units per pack</em> must be a whole
            number between 2 and 1,000,000. This mapping is manager/admin-only
            and may be frozen once repacks reference it.
          </p>

          <label className="mm-field">
            <span className="mm-label">Unit product</span>
            <select
              className="mm-select"
              value={form.unit_product}
              onChange={(e) => handleChange('unit_product', e.target.value)}
              aria-label="Unit product"
            >
              <option value="">— Not a pack —</option>
              {products
                .filter((p) => p.id !== productId)
                .filter((p) => p.active !== false)
                .map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.sku ? `${p.sku} — ` : ''}{p.name}
                  </option>
                ))}
            </select>
          </label>

          <label className="mm-field">
            <span className="mm-label">Units per pack</span>
            <input
              type="number"
              className="mm-input"
              step="1"
              min="2"
              max="1000000"
              value={form.units_per_pack}
              onChange={(e) => handleChange('units_per_pack', e.target.value)}
              aria-label="Units per pack"
              disabled={form.unit_product.trim() === ''}
            />
          </label>
        </section>
      )}

      <section className="form-section">
        <h2 className="mm-card-title">Status</h2>

        <label className="checkbox-field">
          <input
            type="checkbox"
            checked={form.active}
            onChange={(e) => handleChange('active', e.target.checked)}
          />
          <span className="mm-label">Active (visible in sale screen)</span>
        </label>

        <label className="checkbox-field">
          <input
            type="checkbox"
            checked={form.non_stock}
            onChange={(e) => handleChange('non_stock', e.target.checked)}
          />
          <span className="mm-label">Non-stock product{/* (service, no inventory tracking)*/}</span>
        </label>
      </section>

      <footer className="mm-card-footer product-form-actions">
        <button
          type="button"
          className="mm-btn mm-btn--ghost"
          onClick={handleCancel}
          disabled={saving}
        >
          Cancel
        </button>
        <button type="submit" className="mm-btn mm-btn--primary" disabled={saving}>
          {saving ? 'Saving...' : isEdit ? 'Save changes' : 'Create product'}
        </button>
      </footer>
    </>
  );

  return (
    <>
    <div className="mm-page product-page">
      <header className="mm-page-header product-heading">
        <div className="product-heading-copy">
          <button
            type="button"
            className="mm-btn mm-btn--ghost mm-btn--sm product-back"
            onClick={handleCancel}
          >
            Back to inventory
          </button>
          <h1 className="mm-page-title">{isEdit ? 'Edit product' : 'New product'}</h1>
          <p className="mm-page-subtitle">
            {isEdit ? 'Update product details' : 'Add a new product to the catalog'}
          </p>
        </div>
        {isEdit && isManagerOrAdmin && (
          <button
            type="button"
            className="mm-btn mm-btn--danger"
            onClick={handleDelete}
            disabled={saving}
          >
            Delete product
          </button>
        )}
      </header>

      {error && (
        <div className="mm-alert mm-alert--danger" role="alert">
          {error}
        </div>
      )}

      {isEdit ? (
        <div className="edit-layout">
          <form className="mm-card product-form" onSubmit={handleSubmit}>
            {formFields}
          </form>

          <section className="mm-card movements-section">
            <header className="mm-card-header">
              <div>
                <h2 className="mm-card-title">Stock movements</h2>
                <p className="mm-card-subtitle">
                  History of stock changes for this product.
                </p>
              </div>
              {!movementLoading && !movementError && movements.length > 0 && (
                <span className="mm-badge">{movements.length} entries</span>
              )}
            </header>

            {movementLoading && (
              <div className="mm-loading">
                <span className="mm-spinner" aria-hidden="true" />
                Loading...
              </div>
            )}

            {movementError && (
              <div className="mm-alert mm-alert--danger" role="alert">
                {movementError}
              </div>
            )}

            {!movementLoading && !movementError && movements.length === 0 && (
              <div className="mm-empty movements-empty">
                <h3 className="mm-empty-title">No stock movements yet</h3>
                <p className="mm-empty-text">
                  Sales, received stock, damage, adjustments, and repacks
                  (pack ↔ unit conversions) will appear here.
                </p>
              </div>
            )}

            {movements.length > 0 && (
              <div className="mm-table-wrap">
                <table className="mm-table product-movements">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Type</th>
                      <th className="num">Qty</th>
                      <th>Reference</th>
                      <th>Note</th>
                    </tr>
                  </thead>
                  <tbody>
                    {movements.map((movement) => (
                      <tr key={movement.id}>
                        <td>{formatDateTime(movement.created_at, me?.business_timezone)}</td>
                        <td>
                          <span
                            className={`mm-badge ${TYPE_BADGES[movement.movement_type]}`}
                          >
                            {TYPE_LABELS[movement.movement_type]}
                          </span>
                        </td>
                        <td className="num">
                          {movement.quantity > 0 ? '+' : ''}{movement.quantity}
                        </td>
                        <td>{movement.reference || '—'}</td>
                        <td>{movement.note || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      ) : (
        <form className="mm-card product-form" onSubmit={handleSubmit}>
          {formFields}
        </form>
      )}
    </div>

      {categoryModalOpen && (
        <div className="mm-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) closeCategoryModal(); }}>
          <div className="mm-modal" role="dialog" aria-modal="true">
            <header className="mm-modal-header">
              <h2>Create category</h2>
              <button type="button" className="mm-modal-close" onClick={closeCategoryModal} aria-label="Close">×</button>
            </header>
            <form className="mm-modal-body" onSubmit={handleCategoryCreate}>
              {categoryError && <p className="mm-alert mm-alert--danger" role="alert">{categoryError}</p>}
              <label className="mm-field">
                <span className="mm-label">Name <span className="required" aria-hidden="true">*</span></span>
                <input className="mm-input" type="text" value={categoryName} onChange={(e) => setCategoryName(e.target.value)} required autoFocus />
              </label>
              <footer className="mm-modal-footer">
                <button type="button" className="mm-btn mm-btn--ghost" onClick={closeCategoryModal} disabled={categorySaving}>Cancel</button>
                <button type="submit" className="mm-btn mm-btn--primary" disabled={categorySaving}>{categorySaving ? 'Creating...' : 'Create category'}</button>
              </footer>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
