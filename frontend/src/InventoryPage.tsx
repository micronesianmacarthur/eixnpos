import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import { useNavigate } from 'react-router-dom';
import { apiFetch, ApiError } from './api';
import { useAuth } from './authContext';
import { formatDateTime } from './datetime';
import { Icon } from './Icon';
import RepackDialog from './RepackDialog';
import {
  deriveRetailPrice,
  formatRetailPrice,
  parseRetailPrice,
  parseUnitCost,
} from './retailPrice';
import './InventoryPage.css';

interface Product {
  id: number;
  name: string;
  sku: string | null;
  description: string;
  price: string;
  cost: string;
  /** Markup margin percent used to derive `price` from the last received cost. */
  markup_margin: string;
  min_stock: number;
  active: boolean;
  created_at: string;
  updated_at: string;
  quantity: number;
  is_low_stock: boolean;
  non_stock: boolean;
  category_name: string | null;
  unit_product: number | null;
  units_per_pack: number | null;
  unit_product_sku: string | null;
  unit_product_name: string | null;
  pack_parents: {
    id: number;
    sku: string | null;
    name: string;
    units_per_pack: number | null;
  }[];
}

interface RepackRecord {
  id: number;
  reference: string;
  direction: 'split' | 'merge';
  location: string;
  source_sku: string | null;
  source_quantity: number;
  target_sku: string | null;
  target_quantity: number;
  performed_by_name: string | null;
  created_at: string;
}

interface Supplier {
  id: number;
  name: string;
  active?: boolean;
}

interface ReceiveForm {
  supplier: string;
  quantity: string;
  unit_cost: string;
  /** Optional selling price typed by the manager; blank means "derive it". */
  price: string;
  received_at: string;
  reference: string;
  lot_number: string;
  note: string;
}

const EMPTY_RECEIVE: ReceiveForm = {
  supplier: '',
  quantity: '1',
  unit_cost: '',
  price: '',
  received_at: '',
  reference: '',
  lot_number: '',
  note: '',
};

function stockStatus(product: Product): { label: string; badge: string } {
  if (product.quantity === 0) {
    return { label: 'Out', badge: 'mm-badge mm-badge--danger' };
  }
  if (product.is_low_stock) {
    return { label: 'Low', badge: 'mm-badge mm-badge--warning' };
  }
  return { label: 'OK', badge: 'mm-badge mm-badge--success' };
}

function normalizeList<T>(data: T[] | { results: T[] }): T[] {
  return Array.isArray(data) ? data : data.results;
}

/**
 * Lightweight create-only supplier modal used inside the receive dialog.
 * Only the name is collected: contact details stay on the Suppliers page, and
 * the name is the only field the backend requires.
 */
function NewSupplierModal({
  existingNames,
  saving,
  serverError,
  onCancel,
  onSubmit,
}: {
  existingNames: string[];
  saving: boolean;
  serverError: string;
  onCancel: () => void;
  onSubmit: (name: string) => void;
}) {
  const [name, setName] = useState('');
  const [formError, setFormError] = useState('');

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saving) return;

    const trimmed = name.trim();
    if (!trimmed) {
      setFormError('Supplier name is required.');
      return;
    }
    const duplicate = existingNames.some(
      (existing) => existing.trim().toLowerCase() === trimmed.toLowerCase(),
    );
    if (duplicate) {
      setFormError('A supplier with this name already exists.');
      return;
    }
    setFormError('');
    onSubmit(trimmed);
  };

  const error = formError || serverError;

  return (
    <div
      className="mm-modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div
        className="mm-modal new-supplier-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="new-supplier-title"
      >
        <header className="mm-modal-header">
          <h2 id="new-supplier-title" className="mm-modal-title">
            New supplier
          </h2>
          <button
            type="button"
            className="mm-modal-close"
            onClick={onCancel}
            disabled={saving}
            aria-label="Close"
          >
            <Icon name="x" size={20} />
          </button>
        </header>

        <form className="new-supplier-form" onSubmit={handleSubmit} noValidate>
          <div className="mm-modal-body receive-body">
            {error && (
              <div className="mm-alert mm-alert--danger" role="alert">
                {error}
              </div>
            )}

            <label className="mm-field">
              <span className="mm-label">
                Supplier name <span className="required" aria-hidden="true">*</span>
              </span>
              <input
                className="mm-input"
                type="text"
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                  setFormError('');
                }}
                maxLength={200}
                required
              />
            </label>

            <p className="mm-muted small">
              Only the name is required. Contact details can be added later on
              the Suppliers page.
            </p>
          </div>

          <footer className="mm-modal-footer">
            <button
              type="button"
              className="mm-btn mm-btn--ghost"
              onClick={onCancel}
              disabled={saving}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="mm-btn mm-btn--primary"
              disabled={saving}
            >
              {saving ? (
                <>
                  <span className="mm-spinner" aria-hidden="true" /> Creating...
                </>
              ) : (
                'Create supplier'
              )}
            </button>
          </footer>
        </form>
      </div>
    </div>
  );
}

export default function InventoryPage() {
  const navigate = useNavigate();
  const { me } = useAuth();
  const isManagerOrAdmin = me ? (me.user.role === 'manager' || me.user.role === 'admin') : false;

  const [products, setProducts] = useState<Product[]>([]);
  const [search, setSearch] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [suppliersLoading, setSuppliersLoading] = useState(false);
  const [suppliersError, setSuppliersError] = useState('');
  const [receiveOpen, setReceiveOpen] = useState(false);
  const [receiveProduct, setReceiveProduct] = useState<Product | null>(null);
  const [receiveForm, setReceiveForm] = useState<ReceiveForm>(EMPTY_RECEIVE);
  const [receiveError, setReceiveError] = useState('');
  const [receiveSaving, setReceiveSaving] = useState(false);

  const [supplierModalOpen, setSupplierModalOpen] = useState(false);
  const [supplierSaving, setSupplierSaving] = useState(false);
  const [supplierServerError, setSupplierServerError] = useState('');
  const returnFocusToSupplierRef = useRef(false);
  const supplierSelectRef = useRef<HTMLSelectElement>(null);

  const [repackOpen, setRepackOpen] = useState(false);
  const [repackProduct, setRepackProduct] = useState<Product | null>(null);
  const [repackHistory, setRepackHistory] = useState<RepackRecord[]>([]);
  const [repackHistoryError, setRepackHistoryError] = useState('');
  const [repackNotice, setRepackNotice] = useState('');

  const productsById = useMemo(() => {
    const map = new Map<number, Product>();
    for (const p of products) map.set(p.id, p);
    return map;
  }, [products]);

  const loadRepackHistory = useCallback(async () => {
    try {
      const data = await apiFetch<RepackRecord[]>('/api/inventory/repacks/');
      setRepackHistory(Array.isArray(data) ? data : (data as { results: RepackRecord[] }).results);
      setRepackHistoryError('');
    } catch (err) {
      setRepackHistoryError(err instanceof ApiError ? err.message : 'Failed to load repack history');
    }
  }, []);

  useEffect(() => {
    loadRepackHistory();
  }, [loadRepackHistory]);

  const loadProducts = useCallback(async () => {
    try {
      const data = await apiFetch<Product[] | { results: Product[] }>('/api/products/');
      const list = normalizeList(data);
      const sorted = list.filter((p) => p.active !== false).sort((a, b) =>
        String(a.sku || '').localeCompare(String(b.sku || '')),
      );
      setProducts(sorted);
      setError('');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load products');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadProducts();
  }, [loadProducts]);

  const loadSuppliers = useCallback(async () => {
    setSuppliersLoading(true);
    setSuppliersError('');
    try {
      const data = await apiFetch<Supplier[] | { results: Supplier[] }>('/api/suppliers/');
      setSuppliers(normalizeList(data).filter((supplier) => supplier.active !== false));
    } catch (err) {
      setSuppliers([]);
      setSuppliersError(
        err instanceof ApiError ? err.message : 'Failed to load suppliers',
      );
    } finally {
      setSuppliersLoading(false);
    }
  }, []);

  // The supplier list is only needed by the receive dialog; it is reloaded
  // from `openReceive` each time the dialog opens so a supplier created
  // elsewhere is available.

  const closeSupplierModal = useCallback(() => {
    if (supplierSaving) return;
    returnFocusToSupplierRef.current = true;
    setSupplierModalOpen(false);
    setSupplierServerError('');
  }, [supplierSaving]);

  // ESC closes the top-most dialog only: the inline supplier modal when it is
  // open, otherwise the receive dialog.
  useEffect(() => {
    if (!receiveOpen && !receiveProduct) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (supplierModalOpen) {
        closeSupplierModal();
        return;
      }
      setReceiveOpen(false);
      setReceiveProduct(null);
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [receiveOpen, receiveProduct, supplierModalOpen, closeSupplierModal]);

  // After the supplier modal closes, return focus to the supplier select and
  // reveal the newly created option.
  useEffect(() => {
    if (supplierModalOpen || !returnFocusToSupplierRef.current) return;
    returnFocusToSupplierRef.current = false;
    const select = supplierSelectRef.current;
    if (select) {
      select.focus();
      select.selectedOptions[0]?.scrollIntoView({ block: 'nearest' });
    }
  }, [supplierModalOpen]);

  const categories = useMemo(() => {
    const cats = new Set(products.map((p) => p.category_name || 'Uncategorized').filter(Boolean));
    return ['All', ...Array.from(cats).sort()];
  }, [products]);

  const filteredProducts = useMemo(() => {
    const query = search.trim().toLowerCase();
    return products.filter((p) => {
      const matchesSearch =
        !query ||
        p.name.toLowerCase().includes(query) ||
        (p.sku && p.sku.toLowerCase().includes(query));
      const matchesCategory = categoryFilter === 'All' || (p.category_name || 'Uncategorized') === categoryFilter;
      const status = stockStatus(p);
      const matchesStatus = statusFilter === 'All' || status.label === statusFilter;
      return matchesSearch && matchesCategory && matchesStatus;
    });
  }, [products, search, categoryFilter, statusFilter]);

  const lowStockCount = useMemo(
    () => products.filter((p) => p.is_low_stock && p.quantity > 0).length,
    [products]
  );

  const outOfStockCount = useMemo(
    () => products.filter((p) => !p.non_stock && p.quantity === 0).length,
    [products]
  );

  // Read-only suggested price: the same formula the server uses when no retail
  // price is typed. It is helper text only and never writes into the input.
  const receiveSuggestedPrice = useMemo(() => {
    if (!receiveProduct) return null;
    const unitCost = receiveForm.unit_cost.trim();
    if (unitCost === '' || !parseUnitCost(unitCost).ok) return null;
    return deriveRetailPrice(unitCost, receiveProduct.markup_margin || '0');
  }, [receiveProduct, receiveForm.unit_cost]);

  const receiveMarkupMargin = receiveProduct
    ? Number(receiveProduct.markup_margin) || 0
    : 0;

  const receiveSuggestedPriceText =
    receiveSuggestedPrice === null
      ? `Suggested price: none yet — enter a unit cost to see the ${receiveMarkupMargin}% gross-margin price.`
      : `Suggested price: ${formatRetailPrice(receiveSuggestedPrice)} (${receiveMarkupMargin}% gross margin)`;

  const openReceive = (product: Product) => {
    setReceiveProduct(product);
    setReceiveForm(EMPTY_RECEIVE);
    setReceiveError('');
    setSupplierModalOpen(false);
    setSupplierServerError('');
    setReceiveOpen(true);
    void loadSuppliers();
  };

  const openRepack = (product: Product) => {
    setRepackProduct(product);
    setRepackNotice('');
    setRepackOpen(true);
  };

  const closeRepack = () => setRepackOpen(false);

  const handleRepackSuccess = async (reference: string) => {
    setRepackOpen(false);
    setRepackProduct(null);
    setRepackNotice(reference);
    await loadProducts();
    await loadRepackHistory();
  };

  const closeReceive = () => {
    if (receiveSaving) return;
    setReceiveOpen(false);
    setReceiveProduct(null);
    setSupplierModalOpen(false);
    setSupplierServerError('');
  };

  const openSupplierModal = () => {
    if (suppliersLoading || suppliersError) return;
    setSupplierServerError('');
    setSupplierModalOpen(true);
  };

  /** POST the trimmed name, then close the modal and auto-select the supplier. */
  const handleSupplierCreate = async (name: string) => {
    setSupplierSaving(true);
    setSupplierServerError('');
    try {
      const created = await apiFetch<Supplier>('/api/suppliers/', {
        method: 'POST',
        body: JSON.stringify({ name, active: true }),
      });
      setSuppliers((list) => [...list, created]);
      setReceiveForm((current) => ({ ...current, supplier: String(created.id) }));
      returnFocusToSupplierRef.current = true;
      setSupplierModalOpen(false);
    } catch (err) {
      setSupplierServerError(
        err instanceof ApiError ? err.message : 'Failed to create supplier',
      );
    } finally {
      setSupplierSaving(false);
    }
  };

  const handleReceiveSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!receiveProduct) return;

    if (suppliersLoading) {
      setReceiveError('The supplier list is still loading. Try again in a moment.');
      return;
    }
    if (suppliersError) {
      setReceiveError('The supplier list could not be loaded. Use Try again before receiving stock.');
      return;
    }
    if (!receiveForm.supplier) {
      setReceiveError('Select the supplier who delivered this stock.');
      return;
    }

    const quantityText = receiveForm.quantity.trim();
    const qty = Number(quantityText);
    if (
      !/^\d+$/.test(quantityText) ||
      !Number.isSafeInteger(qty) ||
      qty < 1 ||
      qty > 1_000_000
    ) {
      setReceiveError('Enter a whole number of units between 1 and 1,000,000.');
      return;
    }

    const unitCost = parseUnitCost(receiveForm.unit_cost);
    if (!unitCost.ok) {
      setReceiveError(unitCost.error);
      return;
    }

    const retailPrice = parseRetailPrice(receiveForm.price);
    if (!retailPrice.ok) {
      setReceiveError(retailPrice.error);
      return;
    }

    setReceiveSaving(true);
    setReceiveError('');

    try {
      const payload: Record<string, unknown> = {
        supplier: parseInt(receiveForm.supplier, 10),
        quantity: qty,
        unit_cost: receiveForm.unit_cost.trim(),
        // Blank stays null so the server keeps deriving the price; a typed
        // value is submitted unchanged.
        price: retailPrice.value,
        reference: receiveForm.reference.trim(),
        lot_number: receiveForm.lot_number.trim(),
        note: receiveForm.note.trim(),
      };
      if (receiveForm.received_at.trim() !== '') {
        payload.received_at = receiveForm.received_at;
      }
      await apiFetch(`/api/products/${receiveProduct.id}/receive/`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      await loadProducts();
      setReceiveOpen(false);
      setReceiveProduct(null);
    } catch (err) {
      setReceiveError(err instanceof ApiError ? err.message : 'Failed to receive stock');
    } finally {
      setReceiveSaving(false);
    }
  };

  const handleRowClick = (product: Product) => {
    navigate(`/inventory/product/${product.id}`);
  };

  return (
    <div className="mm-page inventory-page">
      <header className="mm-page-header">
        <div>
          <h1 className="mm-page-title">Inventory</h1>
          <p className="mm-page-subtitle">
            {products.length} product{products.length === 1 ? '' : 's'} ·{' '}
            {lowStockCount} low stock · {outOfStockCount} out of stock
          </p>
        </div>
        {isManagerOrAdmin && (
          <button
            type="button"
            className="mm-btn mm-btn--primary"
            onClick={() => navigate('/inventory/new')}
          >
            + New product
          </button>
        )}
      </header>

      {error && (
        <div className="mm-alert mm-alert--danger" role="alert">
          {error}
        </div>
      )}

      <section className="mm-card inventory-panel" aria-label="Products">
        <div className="inventory-toolbar">
          <div className="inventory-field inventory-search">
            <label className="mm-visually-hidden" htmlFor="inventory-search">
              Search products
            </label>
            <input
              id="inventory-search"
              className="mm-input"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by name or SKU"
              aria-label="Search products"
            />
          </div>
          <div className="inventory-filters">
            <div className="inventory-field">
              <label className="mm-visually-hidden" htmlFor="inventory-category">
                Filter by category
              </label>
              <select
                id="inventory-category"
                className="mm-select"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                aria-label="Filter by category"
              >
                {categories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </div>
            <div className="inventory-field">
              <label className="mm-visually-hidden" htmlFor="inventory-status">
                Filter by stock status
              </label>
              <select
                id="inventory-status"
                className="mm-select"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                aria-label="Filter by stock status"
              >
                <option value="All">All status</option>
                <option value="OK">OK</option>
                <option value="Low">Low</option>
                <option value="Out">Out</option>
              </select>
            </div>
          </div>
        </div>

        {loading && (
          <div className="mm-loading" role="status">
            <span className="mm-spinner" aria-hidden="true" />
            Loading products...
          </div>
        )}

        {!loading && !error && filteredProducts.length === 0 && (
          <div className="mm-empty inventory-empty">
            <p className="mm-empty-title">
              {products.length === 0 ? 'No products yet' : 'No matching products'}
            </p>
            <p className="mm-empty-text">
              {products.length === 0
                ? 'Create the first product to start tracking inventory.'
                : 'Try a different search term, category, or stock status.'}
            </p>
          </div>
        )}

        {!loading && filteredProducts.length > 0 && (
          <div className="mm-table-wrap inventory-table-wrap">
            <table className="mm-table inventory-table">
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>Product</th>
                  <th className="num">Retail price</th>
                  <th className="num">Stock</th>
                  <th className="num">Min</th>
                  <th>Status</th>
                  <th>
                    <span className="mm-visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filteredProducts.map((product) => {
                  const status = stockStatus(product);
                  return (
                    <tr
                      key={product.id}
                      className="inventory-row"
                      onClick={() => handleRowClick(product)}
                    >
                      <td className="col-sku">{product.sku || '—'}</td>
                      <td className="col-name">
                        <span className="product-name">{product.name}</span>
                      </td>
                      <td className="col-price num">{new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(Number(product.price) || 0)}</td>
                      <td className="col-stock num">{product.quantity}</td>
                      <td className="col-min num">{product.min_stock}</td>
                      <td className="col-status">
                        <span className={status.badge}>{status.label}</span>
                      </td>
                      <td className="col-actions">
                        <button
                          type="button"
                          className="mm-btn mm-btn--outline mm-btn--sm"
                          onClick={(e) => {
                            e.stopPropagation();
                            openRepack(product);
                          }}
                          aria-label={`Repack ${product.name}`}
                          title="Repack"
                          disabled={product.non_stock}
                        >
                          Repack
                        </button>
                        {isManagerOrAdmin && (
                          <button
                            type="button"
                            className="mm-btn mm-btn--outline mm-btn--sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              openReceive(product);
                            }}
                            aria-label={`Receive stock for ${product.name}`}
                            title="Receive stock"
                            disabled={receiveSaving}
                          >
                            Receive
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Repack history (read-only, no edit/delete controls) */}
      <section className="mm-card inventory-panel" aria-label="Repack history">
        <header className="mm-card-header">
          <div>
            <h2 className="mm-card-title">Repack history</h2>
            <p className="mm-card-subtitle">
              Conversions between a pack and its unit product.
            </p>
          </div>
          {!repackHistoryError && repackHistory.length > 0 && (
            <span className="mm-badge">{repackHistory.length}{repackHistory.length === 1 ? ' conversion' : ' conversions'}</span>
          )}
        </header>

        {repackHistoryError && (
          <div className="mm-alert mm-alert--danger" role="alert">
            {repackHistoryError}
          </div>
        )}

        {!repackHistoryError && repackHistory.length === 0 && (
          <div className="mm-empty movements-empty">
            <h3 className="mm-empty-title">No repacks recorded</h3>
            <p className="mm-empty-text">
              A repack converts units between a pack and its unit product. Record one
              with the Repack action on a product row.
            </p>
          </div>
        )}

        {repackHistory.length > 0 && (
          <div className="mm-table-wrap">
            <table className="mm-table repack-history-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Reference</th>
                  <th>Direction</th>
                  <th>From (SKU × qty)</th>
                  <th>To (SKU × qty)</th>
                  <th>Operator</th>
                  <th>Location</th>
                </tr>
              </thead>
              <tbody>
                {repackHistory.map((repack) => (
                  <tr key={repack.id}>
                    <td>{formatDateTime(repack.created_at, me?.business_timezone)}</td>
                    <td>{repack.reference}</td>
                    <td>
                      <span className={`mm-badge ${repack.direction === 'split' ? 'mm-badge--warning' : 'mm-badge--success'}`}>
                        {repack.direction === 'split' ? 'Split' : 'Merge'}
                      </span>
                    </td>
                    <td>{repack.source_sku || '—'} × {repack.source_quantity}</td>
                    <td>{repack.target_sku || '—'} × {repack.target_quantity}</td>
                    <td>{repack.performed_by_name || '—'}</td>
                    <td>{repack.location}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {repackNotice && (
        <div className="mm-alert mm-alert--success repack-notice" role="status">
          Repack recorded — reference <strong>{repackNotice}</strong>.
          <button type="button" className="mm-btn mm-btn--ghost mm-btn--sm" onClick={() => setRepackNotice('')} aria-label="Dismiss">
            Dismiss
          </button>
        </div>
      )}

      {/* Repack stock modal */}
      {repackOpen && repackProduct && (
        <RepackDialog
          product={repackProduct}
          productsById={productsById}
          onClose={closeRepack}
          onSuccess={handleRepackSuccess}
        />
      )}

      {/* Receive stock modal */}
      {receiveOpen && receiveProduct && (
        <div
          className="mm-modal-backdrop"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) closeReceive();
          }}
        >
          <div
            className="mm-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="receive-title"
          >
            <header className="mm-modal-header">
              <h2 id="receive-title" className="mm-modal-title">
                Receive stock
              </h2>
              <button
                type="button"
                className="mm-modal-close"
                onClick={closeReceive}
                aria-label="Close"
              >
                <Icon name="x" size={20} />
              </button>
            </header>
            <form className="receive-form" onSubmit={handleReceiveSubmit} noValidate>
              <div className="mm-modal-body receive-body">
                <p className="mm-muted">
                  Receive stock for <strong>{receiveProduct.name}</strong>. Current
                  stock: <strong>{receiveProduct.quantity}</strong> (min:{' '}
                  {receiveProduct.min_stock}).
                </p>

                {receiveError && (
                  <div className="mm-alert mm-alert--danger" role="alert">
                    {receiveError}
                  </div>
                )}

                <div className="mm-field">
                  <label className="mm-label" htmlFor="receive-supplier">
                    Supplier <span className="required" aria-hidden="true">*</span>
                  </label>
                  <div className="receive-supplier-row">
                    <select
                      id="receive-supplier"
                      ref={supplierSelectRef}
                      className="mm-select"
                      value={receiveForm.supplier}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, supplier: e.target.value }))
                      }
                      aria-busy={suppliersLoading || undefined}
                      autoFocus
                    >
                      <option value="">— Select supplier —</option>
                      {suppliers.map((supplier) => (
                        <option key={supplier.id} value={String(supplier.id)}>
                          {supplier.name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="mm-btn mm-btn--outline"
                      onClick={openSupplierModal}
                      disabled={suppliersLoading || suppliersError !== ''}
                      title="New supplier"
                    >
                      + New
                    </button>
                  </div>

                  {suppliersLoading && (
                    <span className="mm-loading receive-supplier-status" role="status">
                      <span className="mm-spinner" aria-hidden="true" />
                      Loading suppliers...
                    </span>
                  )}

                  {suppliersError && (
                    <div className="mm-alert mm-alert--danger receive-supplier-error" role="alert">
                      <span>{suppliersError}</span>
                      <button
                        type="button"
                        className="mm-btn mm-btn--ghost mm-btn--sm"
                        onClick={() => void loadSuppliers()}
                      >
                        Try again
                      </button>
                    </div>
                  )}
                </div>

                <div className="field-row">
                  <label className="mm-field">
                    <span className="mm-label">Quantity to receive</span>
                    <input
                      className="mm-input"
                      type="number"
                      min="1"
                      max={1_000_000}
                      step="1"
                      value={receiveForm.quantity}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, quantity: e.target.value }))
                      }
                      required
                    />
                  </label>

                  <label className="mm-field">
                    <span className="mm-label">Unit cost</span>
                    <input
                      className="mm-input"
                      type="text"
                      inputMode="decimal"
                      value={receiveForm.unit_cost}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, unit_cost: e.target.value }))
                      }
                      placeholder="e.g. 4.50"
                      required
                    />
                  </label>

                  <div className="mm-field">
                    <label className="mm-label" htmlFor="receive-retail-price">
                      retail price
                    </label>
                    <input
                      className="mm-input receive-price-input"
                      type="number"
                      inputMode="decimal"
                      step="any"
                      id="receive-retail-price"
                      value={receiveForm.price}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, price: e.target.value }))
                      }
                      aria-describedby="receive-retail-price-suggested"
                    />
                    <span
                      className="receive-price-hint"
                      id="receive-retail-price-suggested"
                      data-testid="receive-retail-price-suggested"
                    >
                      {receiveSuggestedPriceText}
                    </span>
                  </div>
                </div>

                <div className="field-row">
                  <label className="mm-field">
                    <span className="mm-label">Received date</span>
                    <input
                      className="mm-input"
                      type="datetime-local"
                      value={receiveForm.received_at}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, received_at: e.target.value }))
                      }
                    />
                  </label>

                  <label className="mm-field">
                    <span className="mm-label">Reference / document no.</span>
                    <input
                      className="mm-input"
                      type="text"
                      value={receiveForm.reference}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, reference: e.target.value }))
                      }
                      maxLength={128}
                      placeholder="e.g. PO #1234 or delivery note"
                    />
                  </label>
                </div>

                <div className="field-row">
                  <label className="mm-field">
                    <span className="mm-label">Lot / batch number</span>
                    <input
                      className="mm-input"
                      type="text"
                      value={receiveForm.lot_number}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, lot_number: e.target.value }))
                      }
                      maxLength={64}
                      placeholder="Optional, e.g. LOT-A17"
                    />
                  </label>

                  <label className="mm-field">
                    <span className="mm-label">Note</span>
                    <input
                      className="mm-input"
                      type="text"
                      value={receiveForm.note}
                      onChange={(e) =>
                        setReceiveForm((c) => ({ ...c, note: e.target.value }))
                      }
                      maxLength={200}
                      placeholder="Optional"
                    />
                  </label>
                </div>
              </div>

              <footer className="mm-modal-footer">
                <button
                  type="button"
                  className="mm-btn mm-btn--ghost"
                  onClick={closeReceive}
                  disabled={receiveSaving}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="mm-btn mm-btn--primary"
                  disabled={receiveSaving || suppliersLoading || suppliersError !== ''}
                >
                  {receiveSaving ? 'Receiving...' : 'Confirm receive'}
                </button>
              </footer>
            </form>

            {supplierModalOpen && (
              <NewSupplierModal
                existingNames={suppliers.map((supplier) => supplier.name)}
                saving={supplierSaving}
                serverError={supplierServerError}
                onCancel={closeSupplierModal}
                onSubmit={(name) => void handleSupplierCreate(name)}
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
