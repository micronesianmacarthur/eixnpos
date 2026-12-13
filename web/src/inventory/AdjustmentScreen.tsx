/**
 * `/inventory/adjustments/:id` — one sheet or one final document (inventory-adjustments PRD §1.2,
 * §7, §8; spec §8).
 *
 * The same route answers both because the document is the sheet after posting: while the payload's
 * state is `OPEN` this renders the blind sheet, and after posting or cancelling it renders the
 * read-only document that opens on differences (ADR 0023).
 *
 * The manager's two extra states are addressable — `?mode=preview` and `?mode=post` — so a link can
 * open the posting confirmation directly. They are manager/admin only: a cashier's deep link
 * renders `/403`, and the buttons are absent from her sheet rather than present-but-disabled
 * (frontend.md §3, spec §7).
 */

import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { Link as RouterLink, Navigate, useNavigate, useParams, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { fetchCategories } from "./api";
import { readMode, readShow, withFilter } from "./adjustmentRules";
import { fetchAdjustment, previewAdjustment } from "./adjustmentsApi";
import { DocumentView } from "./DocumentView";
import { OpenSheet } from "./OpenSheet";
import { PreviewPanel } from "./PreviewPanel";

export function AdjustmentScreen() {
  const { id } = useParams();
  const adjustmentId = Number.parseInt(id ?? "", 10);
  const validId = Number.isFinite(adjustmentId) && adjustmentId > 0;
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : "";
  const staff = role === "MANAGER" || role === "ADMIN";

  const mode = readMode(params);
  const show = readShow(params);
  // A cashier has no business in the manager's confirmation, including by URL (spec §7).
  const forbidden = mode !== null && !staff;

  const detailQuery = useResourceQuery(
    "adjustment",
    () => fetchAdjustment(adjustmentId),
    { id: adjustmentId },
    { enabled: validId && !forbidden },
  );
  const detail = detailQuery.data ?? null;
  const open = detail?.adjustment.state === "OPEN";

  // `preview` is a read-shaped POST (§3, A8): it writes nothing, and it is the only payload that
  // reveals the blind figures before posting.
  const previewQuery = useResourceQuery(
    "adjustmentPreview",
    () => previewAdjustment(adjustmentId),
    { id: adjustmentId, mode },
    { enabled: validId && staff && mode !== null && open === true },
  );

  const categories = useResourceQuery("categories", () => fetchCategories("active"));
  const categoryName =
    detail === null || detail.adjustment.scope_category_id === null
      ? null
      : (categories.data?.results.find(
          (row) => row.id === detail.adjustment.scope_category_id,
        )?.name ?? null);

  if (forbidden) {
    return <Navigate to="/403" replace />;
  }

  const closeMode = (): void => {
    setParams(withFilter(params, "mode", null));
  };

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            Stock count
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Counting changes no stock. A manager posts the sheet; posting is the record.
          </Typography>
        </Stack>
        <Button component={RouterLink} to="/inventory/adjustments" data-testid="back-to-counts">
          All counts
        </Button>
      </Stack>

      {!validId ? (
        <Typography variant="body2" color="text.secondary" data-testid="count-missing">
          That stock count does not exist.
        </Typography>
      ) : detail === null ? (
        detailQuery.isPending ? (
          <Paper sx={{ p: 2 }} data-testid="count-loading">
            <Skeleton height={36} />
            <Skeleton height={36} />
            <Skeleton height={36} />
          </Paper>
        ) : (
          <ErrorPanel
            error={detailQuery.error}
            emptyState={
              <Typography variant="body2" color="text.secondary" data-testid="count-missing">
                That stock count does not exist.
              </Typography>
            }
            onRetry={() => void detailQuery.refetch()}
          />
        )
      ) : open ? (
        <Stack spacing={2}>
          {mode === null || !staff ? null : (
            <PreviewPanel
              adjustmentId={adjustmentId}
              lines={detail.lines}
              preview={previewQuery.data ?? null}
              previewError={previewQuery.error}
              onRetry={() => void previewQuery.refetch()}
              onClose={closeMode}
              onPosted={() => navigate(`/inventory/adjustments/${adjustmentId}`, { replace: true })}
              openPost={mode === "post"}
            />
          )}
          <OpenSheet
            detail={detail}
            staff={staff}
            onPreview={() => setParams(withFilter(params, "mode", "preview"))}
          />
        </Stack>
      ) : (
        <DocumentView
          detail={detail}
          categoryName={categoryName}
          show={show}
          onShow={(next) =>
            setParams(withFilter(params, "show", next === "differences" ? null : next))
          }
        />
      )}
    </Stack>
  );
}
