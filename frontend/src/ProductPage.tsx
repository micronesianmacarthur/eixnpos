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
import { resolveMappingPayload } from './productMappingPayload';
import {
  DEFAULT_TARGET_MARGIN_PERCENT,
  computeSuggestedPrice,
  parseMarginPercent,
  resolveTargetMarginPercent,
} from './suggestedPrice';
import './ProductPage.css';

interface Product {
  id: number;
  name: string;
  sku: string | null;
  category: number | null;
  category_name: string | null;
  description: string;
  price: string;
  cost: string;
  markup_margin: string;
  min_stock: number;
  supplier: number | null;
  supplier_name: string | null;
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

interface Supplier {
  id: number;
  name: string;
  contact_name: string;
  email: string;
  phone: string;
  address: string;
  notes: string;
  active: boolean;
  created_at: string;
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
  price: string;
  cost: string;
  markup_margin: string;
  min_stock: string;
  supplier: string;
  active: boolean;
  non_stock: boolean;
  initial_stock: string;
  unit_product: string;
  units_per_pack: string;
}

const EMPTY_FORM: ProductForm = {
  name: '',
  sku: '',
  category: '',
  description: '',
  price: '0.00',
  cost: '0.00',
  // A new product has no margin of its own yet: the field is filled from the
  // store-wide default in Settings once that request resolves (see
  // `defaultMarginPercent` below), so the suggestion and the input start from
  // the same value.
  markup_margin: '',
  min_stock: '0',
  supplier: '',
  active: true,
  non_stock: false,
  initial_stock: '0',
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

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(undefined, { hour12: false });
}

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

  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [categories, setCategories] = useState<{ id: number; name: string; active?: boolean }[]>([]);
  const [products, setProducts] = useState<Product[]>([]);

  const [categoryModalOpen, setCategoryModalOpen] = useState(false);
  const [categoryName, setCategoryName] = useState('');
  const [categorySaving, setCategorySaving] = useState(false);
  const [categoryError, setCategoryError] = useState('');

  const [supplierModalOpen, setSupplierModalOpen] = useState(false);
  const [supplierName, setSupplierName] = useState('');
  const [supplierSaving, setSupplierSaving] = useState(false);
  const [supplierError, setSupplierError] = useState('');
  const [movements, setMovements] = useState<StockMovement[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [movementLoading, setMovementLoading] = useState(false);
  const [movementError, setMovementError] = useState('');
  const [error, setError] = useState('');

  const [form, setForm] = useState<ProductForm>(EMPTY_FORM);
  /**
   * Store-wide default margin from Settings → Pricing, or `null` until the
   * request resolves. It seeds the create form's margin input; the suggestion
   * itself is always computed from the live form value, never from this.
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
      resolved = resolveTargetMarginPercent(data?.default_target_margin_percent);
    } catch {
      // Pricing settings are advisory. If the request fails (or the backend
      // predates the endpoint) use the documented fallback rather than
      // blocking the product form.
    }
    setDefaultMarginPercent(resolved);
    setMarginLoading(false);
  }, []);

  const loadSuppliers = useCallback(async () => {
    try {
      const data = await apiFetch<Supplier[] | { results: Supplier[] }>('/api/suppliers/');
      const list = Array.isArray(data) ? data : data.results;
      setSuppliers(list.filter((s) => s.active !== false));
    } catch {
      // non-fatal
    }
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
        price: product.price,
        cost: product.cost,
        markup_margin: product.markup_margin || '10',
        min_stock: String(product.min_stock),
        supplier: product.supplier ? String(product.supplier) : '',
        active: product.active,
        non_stock: product.non_stock,
        initial_stock: '0',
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
      loadSuppliers(),
      loadCategories(),
      loadProduct(),
      loadPricingSettings(),
    ]);
  }, [loadSuppliers, loadCategories, loadProduct, loadPricingSettings]);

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

  const openSupplierModal = () => {
    setSupplierName('');
    setSupplierError('');
    setSupplierModalOpen(true);
  };

  const closeSupplierModal = () => {
    if (supplierSaving) return;
    setSupplierModalOpen(false);
  };

  const handleSupplierCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = supplierName.trim();
    if (!name) {
      setSupplierError('Name is required.');
      return;
    }
    setSupplierSaving(true);
    setSupplierError('');
    try {
      const created = await apiFetch<Supplier>('/api/suppliers/', {
        method: 'POST',
        body: JSON.stringify({ name }),
      });
      setSuppliers((prev) => [...prev, created].sort((a, b) => a.name.localeCompare(b.name)));
      handleChange('supplier', String(created.id));
      setSupplierModalOpen(false);
    } catch (err) {
      if (err instanceof ApiError && err.data && typeof err.data === 'object') {
        const data = err.data as Record<string, unknown>;
        const first = Object.values(data).flat().find((v) => typeof v === 'string');
        setSupplierError(typeof first === 'string' ? first : err.message);
      } else {
        setSupplierError(err instanceof ApiError ? err.message : 'Failed to create supplier');
      }
    } finally {
      setSupplierSaving(false);
    }
  };

  const validateForm = (): string | null => {
    if (!form.name.trim()) return 'Name is required.';
    if (toNumber(form.price) < 0) return 'Price cannot be negative.';
    if (toNumber(form.cost) < 0) return 'Cost cannot be negative.';
    if (toNumber(form.min_stock) < 0) return 'Min stock cannot be negative.';
    if (!isEdit && toNumber(form.initial_stock) < 0) return 'Initial stock cannot be negative.';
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
      price: form.price.trim() || '0',
      cost: form.cost.trim() || '0',
      markup_margin:
        form.markup_margin.trim() ||
        String(defaultMarginPercent ?? DEFAULT_TARGET_MARGIN_PERCENT),
      min_stock: parseInt(form.min_stock, 10) || 0,
      supplier: form.supplier ? parseInt(form.supplier, 10) : null,
      active: form.active,
      non_stock: form.non_stock,
    };
    // Pack mapping is manager/admin-only in the UI; send it only when the
    // current user is allowed to set it (the API still enforces this). When an
    // existing pack mapping is cleared ("— Not a pack —"), PATCH semantics
    // would keep the old value unless we send an explicit null, so send
    // nulls for a cleared mapping instead of omitting the keys (S3 / R1.1).
    resolveMappingPayload(payload, form, isManagerOrAdmin);

    try {
      if (isEdit && productId) {
        await apiFetch<Product>(`/api/products/${productId}/`, {
          method: 'PATCH',
          body: JSON.stringify(payload),
        });
        navigate('/inventory', { replace: true });
      } else {
        const saved = await apiFetch<Product>('/api/products/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        const initialQty = parseInt(form.initial_stock, 10) || 0;
        if (initialQty > 0) {
          await apiFetch(`/api/products/${saved.id}/receive/`, {
            method: 'POST',
            body: JSON.stringify({
              quantity: initialQty,
              unit_cost: payload.cost,
              note: 'Initial stock',
            }),
          });
        }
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

  // Derived on every render from the live form values: the cost input and the
  // product's own margin input. Nothing else feeds the suggestion, so editing
  // either recalculates it immediately and the input and hint can never
  // disagree. An unusable margin (blank, or 100% and above) means there is no
  // price to suggest — never Infinity. An empty cost yields an empty
  // suggestion instead of "0.00".
  const activeMarginPercent = parseMarginPercent(form.markup_margin);
  const suggestedPrice =
    activeMarginPercent === null
      ? ''
      : computeSuggestedPrice(form.cost, activeMarginPercent);
  const suggestedPriceHint = (() => {
    if (activeMarginPercent === null) {
      return 'Suggested price: none yet — enter a margin below 100% to calculate it';
    }
    if (suggestedPrice === '') {
      return `Suggested price: none yet — enter a cost to see the ${activeMarginPercent}% gross-margin price`;
    }
    return `Suggested price: ${suggestedPrice} (${activeMarginPercent}% gross margin)`;
  })();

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


        <div className="mm-field">
          <span className="mm-label">Supplier</span>
          <div className="field-row" style={{ gridTemplateColumns: '1fr auto', gap: '0.5rem' }}>
            <select
              className="mm-select"
              value={form.supplier}
              onChange={(e) => handleChange('supplier', e.target.value)}
              aria-label="Supplier"
            >
              <option value="">— No supplier —</option>
              {suppliers.map((supplier) => (
                <option key={supplier.id} value={String(supplier.id)}>
                  {supplier.name}
                </option>
              ))}
            </select>
            <button type="button" className="mm-btn mm-btn--ghost" onClick={openSupplierModal} aria-label="Create supplier">
              +
            </button>
          </div>
        </div>
      </section>

      <section className="form-section">
        <h2 className="mm-card-title">Pricing &amp; stock</h2>

        <div className="field-row">
          <label className="mm-field">
            <span className="mm-label">
              Cost <span className="required" aria-hidden="true">*</span>
            </span>
            <input
              type="number"
              className="mm-input"
              step="0.01"
              min="0"
              value={form.cost}
              onChange={(e) => handleChange('cost', e.target.value)}
              aria-label="Cost"
              required
            />
          </label>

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
              Retail price <span className="required" aria-hidden="true">*</span>
            </span>
            <input
              type="number"
              className="mm-input"
              step="0.01"
              min="0"
              value={form.price}
              onChange={(e) => handleChange('price', e.target.value)}
              aria-label="Retail price"
              aria-describedby="retail-price-suggested"
              required
            />
            <span className="mm-hint" id="retail-price-suggested">
              {suggestedPriceHint}
            </span>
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

          {!isEdit && (
            <label className="mm-field">
              <span className="mm-label">Initial stock</span>
              <input
                type="number"
                className="mm-input"
                step="1"
                min="0"
                value={form.initial_stock}
                onChange={(e) => handleChange('initial_stock', e.target.value)}
                aria-label="Initial stock"
                placeholder="Optional, e.g. 50"
              />
            </label>
          )}
        </div>
      </section>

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
                        <td>{formatDate(movement.created_at)}</td>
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

      {supplierModalOpen && (
        <div className="mm-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) closeSupplierModal(); }}>
          <div className="mm-modal" role="dialog" aria-modal="true">
            <header className="mm-modal-header">
              <h2>Create supplier</h2>
              <button type="button" className="mm-modal-close" onClick={closeSupplierModal} aria-label="Close">×</button>
            </header>
            <form className="mm-modal-body" onSubmit={handleSupplierCreate}>
              {supplierError && <p className="mm-alert mm-alert--danger" role="alert">{supplierError}</p>}
              <label className="mm-field">
                <span className="mm-label">Name <span className="required" aria-hidden="true">*</span></span>
                <input className="mm-input" type="text" value={supplierName} onChange={(e) => setSupplierName(e.target.value)} required autoFocus />
              </label>
              <footer className="mm-modal-footer">
                <button type="button" className="mm-btn mm-btn--ghost" onClick={closeSupplierModal} disabled={supplierSaving}>Cancel</button>
                <button type="submit" className="mm-btn mm-btn--primary" disabled={supplierSaving}>{supplierSaving ? 'Creating...' : 'Create supplier'}</button>
              </footer>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
