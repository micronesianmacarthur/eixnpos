import { useMemo, useState, type FormEvent } from 'react';
import { apiFetch, ApiError } from './api';
import { Icon } from './Icon';
import {
  buildCandidates,
  repackPreview,
  repackValuation,
  type PackCandidate,
  type RepackProduct,
} from './repackMath';
import { deriveNickelPrice, formatRetailPrice, parseOptionalMoney } from './retailPrice';

const CHILD_UNIT_COST_LABEL = 'child unit cost';
const CHILD_SELLING_PRICE_LABEL = 'child selling price';

interface RepackDialogProps {
  product: RepackProduct;
  productsById: Map<number, RepackProduct>;
  onClose: () => void;
  onSuccess: (reference: string) => void;
}

export default function RepackDialog({
  product,
  productsById,
  onClose,
  onSuccess,
}: RepackDialogProps) {
  const candidates = useMemo(() => buildCandidates(product), [product]);

  const [candidateId, setCandidateId] = useState<string>(
    candidates.length === 1 ? String(candidates[0].targetId) : '',
  );
  const [quantity, setQuantity] = useState('');
  const [note, setNote] = useState('');
  // null = follow the suggestion; a string is an explicit operator value, and an
  // empty string means "leave it blank" (the field is then omitted from the
  // POST so the server derives it from the consumed FIFO lots).
  const [childCostOverride, setChildCostOverride] = useState<string | null>(null);
  const [childPriceOverride, setChildPriceOverride] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const selectedCandidate: PackCandidate | undefined = candidates.find(
    (c) => String(c.targetId) === candidateId,
  );
  const targetProduct = selectedCandidate
    ? productsById.get(selectedCandidate.targetId)
    : undefined;

  const qty = quantity.trim() === '' ? 0 : Number(quantity);

  const preview = useMemo(() => {
    if (!selectedCandidate || !Number.isInteger(qty) || qty < 1) return null;
    if (!targetProduct) return null;
    return repackPreview(product, selectedCandidate, qty, targetProduct.quantity);
  }, [selectedCandidate, qty, product, targetProduct]);

  // Auto-population (R1/R2): the consumed source value per produced target
  // unit, and the target product's own margin applied to it, rounded up to the
  // nearest nickel.
  const suggested = useMemo(
    () =>
      selectedCandidate
        ? repackValuation(product, selectedCandidate, targetProduct)
        : { childUnitCost: null, childSellingPrice: null },
    [selectedCandidate, product, targetProduct],
  );

  const targetMargin = String(targetProduct?.markup_margin ?? '0');
  const marginPercent = Number(targetMargin) || 0;

  const childCostText = childCostOverride ?? suggested.childUnitCost ?? '';
  const childCostParse = parseOptionalMoney(childCostText, CHILD_UNIT_COST_LABEL);

  // The price follows the *current* cost (R2.4) unless an explicit price wins.
  const derivedPrice =
    childCostParse.ok && childCostParse.value !== null
      ? deriveNickelPrice(childCostParse.value, targetMargin)
      : '';
  const childPriceText = childPriceOverride ?? derivedPrice;
  const childPriceParse = parseOptionalMoney(
    childPriceText,
    CHILD_SELLING_PRICE_LABEL,
  );

  const childCostError = childCostParse.ok ? '' : childCostParse.error;
  const childPriceError = childPriceParse.ok ? '' : childPriceParse.error;
  const hasOverride =
    childCostOverride !== null || childPriceOverride !== null;

  const resetSuggestions = () => {
    setChildCostOverride(null);
    setChildPriceOverride(null);
  };

  const childCostHint = suggested.childUnitCost
    ? `Suggested ${formatRetailPrice(suggested.childUnitCost)}: ${formatRetailPrice(
        String(product.cost ?? 0),
      )} ${selectedCandidate?.direction === 'split' ? '÷' : '×'} ${
        selectedCandidate?.ratio
      } units per pack.`
    : 'No source cost on record — leave blank to use the server default.';
  const childPriceHint = derivedPrice
    ? `Suggested ${formatRetailPrice(derivedPrice)} (${marginPercent}% margin, rounded up to the nearest 5¢).`
    : 'Enter a cost to see the suggested price.';

  const canSubmit =
    !!selectedCandidate &&
    preview?.valid === true &&
    childCostParse.ok &&
    childPriceParse.ok &&
    !saving;

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit || !selectedCandidate || !childCostParse.ok || !childPriceParse.ok) {
      return;
    }

    setSaving(true);
    setError('');
    try {
      const body: Record<string, unknown> = {
        source_product: product.id,
        target_product: selectedCandidate.targetId,
        source_quantity: qty,
        ...(note.trim() ? { note: note.trim() } : {}),
      };
      // A blank field is omitted so the server derives its default from the
      // FIFO lots it actually consumes.
      if (childCostParse.value !== null) {
        body.child_unit_cost = childCostParse.value;
      }
      if (childPriceParse.value !== null) {
        body.child_selling_price = childPriceParse.value;
      }
      const created = await apiFetch<{ reference: string }>('/api/inventory/repack/', {
        method: 'POST',
        body: JSON.stringify(body),
      });
      onSuccess(created.reference);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to record repack.');
      setSaving(false);
    }
  };

  if (candidates.length === 0) {
    return (
      <div className="mm-modal-backdrop" onMouseDown={onClose}>
        <div
          className="mm-modal"
          role="dialog"
          aria-modal="true"
          aria-labelledby="repack-no-title"
        >
          <header className="mm-modal-header">
            <h2 id="repack-no-title" className="mm-modal-title">
              Repack stock
            </h2>
            <button type="button" className="mm-modal-close" onClick={onClose} aria-label="Close">
              <Icon name="x" size={20} />
            </button>
          </header>
          <div className="mm-modal-body">
            <p className="mm-muted">
              <strong>{product.name}</strong> is not configured as a pack or a
              pack child, so there is nothing to repack it into. A manager must
              configure the pack mapping first.
            </p>
          </div>
          <footer className="mm-modal-footer">
            <button type="button" className="mm-btn mm-btn--ghost" onClick={onClose}>
              Close
            </button>
          </footer>
        </div>
      </div>
    );
  }

  return (
    <div className="mm-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget && !saving) onClose(); }}>
      <div
        className="mm-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="repack-title"
      >
        <header className="mm-modal-header">
          <h2 id="repack-title" className="mm-modal-title">
            Repack stock
          </h2>
          <button
            type="button"
            className="mm-modal-close"
            onClick={() => { if (!saving) onClose(); }}
            aria-label="Close"
          >
            <Icon name="x" size={20} />
          </button>
        </header>
        <form className="repack-form" onSubmit={handleSubmit}>
          <div className="mm-modal-body repack-body">
            <p className="mm-muted">
              Convert units of <strong>{product.name}</strong> (on hand:{' '}
              <strong>{product.quantity}</strong>).
            </p>

            {error && (
              <div className="mm-alert mm-alert--danger" role="alert">
                {error}
              </div>
            )}

            {candidates.length > 1 && (
              <label className="mm-field">
                <span className="mm-label">Convert into</span>
                <select
                  className="mm-select"
                  value={candidateId}
                  onChange={(e) => {
                    setCandidateId(e.target.value);
                    // The suggestion is per target product; do not carry an
                    // override typed for a different pack across.
                    resetSuggestions();
                  }}
                  aria-label="Target pack"
                >
                  <option value="">— Select target —</option>
                  {candidates.map((c) => (
                    <option key={c.targetId} value={String(c.targetId)}>
                      {c.label} ({c.direction === 'split' ? 'split' : 'merge'}, {c.ratio}/pack)
                    </option>
                  ))}
                </select>
              </label>
            )}

            {candidates.length === 1 && selectedCandidate && (
              <p className="mm-muted">
                Convert into <strong>{selectedCandidate.label}</strong> (
                {selectedCandidate.direction === 'split' ? 'split' : 'merge'},{' '}
                {selectedCandidate.ratio} units per pack).
              </p>
            )}

            <label className="mm-field">
              <span className="mm-label">Source quantity</span>
              <input
                className="mm-input"
                type="number"
                min="1"
                step="1"
                inputMode="numeric"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                placeholder="Whole units"
                required
                autoFocus
              />
            </label>

            {preview && (
              <div className="repack-preview">
                <p className="mm-muted">
                  {selectedCandidate!.direction === 'split' ? 'Produce' : 'Produce'}{' '}
                  <strong>{preview.targetQuantity ?? '—'}</strong> units →
                  {product.sku || product.name}. Source on hand becomes{' '}
                  <strong>{preview.sourceOnHand ?? '—'}</strong>; target on hand
                  becomes <strong>{preview.targetOnHand ?? '—'}</strong>.
                </p>
              </div>
            )}

            {preview?.valid === false && (
              <div className="mm-alert mm-alert--warning" role="alert">
                {preview.reason}
              </div>
            )}

            {selectedCandidate && (
              <>
                <div className="field-row repack-valuation-row">
                  <div className="mm-field">
                    <label className="mm-label" htmlFor="repack-child-cost">
                      Child unit cost
                    </label>
                    <input
                      className="mm-input repack-money-input"
                      type="text"
                      inputMode="decimal"
                      id="repack-child-cost"
                      value={childCostText}
                      onChange={(e) => setChildCostOverride(e.target.value)}
                      placeholder="0.00"
                      aria-invalid={childCostError ? true : undefined}
                      aria-describedby={
                        childCostError
                          ? 'repack-child-cost-hint repack-child-cost-error'
                          : 'repack-child-cost-hint'
                      }
                    />
                    <span className="mm-hint" id="repack-child-cost-hint">
                      {childCostHint}
                    </span>
                    {childCostError && (
                      <span
                        className="mm-error-text"
                        id="repack-child-cost-error"
                        role="alert"
                      >
                        {childCostError}
                      </span>
                    )}
                  </div>

                  <div className="mm-field">
                    <label className="mm-label" htmlFor="repack-child-price">
                      Child selling price
                    </label>
                    <input
                      className="mm-input repack-money-input"
                      type="text"
                      inputMode="decimal"
                      id="repack-child-price"
                      value={childPriceText}
                      onChange={(e) => setChildPriceOverride(e.target.value)}
                      placeholder="0.00"
                      aria-invalid={childPriceError ? true : undefined}
                      aria-describedby={
                        childPriceError
                          ? 'repack-child-price-hint repack-child-price-error'
                          : 'repack-child-price-hint'
                      }
                    />
                    <span className="mm-hint" id="repack-child-price-hint">
                      {childPriceHint}
                    </span>
                    {childPriceError && (
                      <span
                        className="mm-error-text"
                        id="repack-child-price-error"
                        role="alert"
                      >
                        {childPriceError}
                      </span>
                    )}
                  </div>
                </div>

                {hasOverride && (
                  <button
                    type="button"
                    className="mm-btn mm-btn--ghost mm-btn--sm repack-restore-suggested"
                    onClick={resetSuggestions}
                  >
                    Restore suggested values
                  </button>
                )}
              </>
            )}

            <label className="mm-field">
              <span className="mm-label">Note</span>
              <input
                className="mm-input"
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={500}
                placeholder="Optional"
              />
            </label>
          </div>

          <footer className="mm-modal-footer">
            <button
              type="button"
              className="mm-btn mm-btn--ghost"
              onClick={onClose}
              disabled={saving}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="mm-btn mm-btn--primary"
              disabled={!canSubmit}
            >
              {saving ? 'Recording...' : 'Confirm repack'}
            </button>
          </footer>
        </form>
      </div>
    </div>
  );
}
