/**
 * The category panel of the catalogue screen (inventory PRD §1.6, spec §7-§8).
 *
 * Create, rename and archive all live here, in the Inventory screen area, and only a manager or
 * admin opens it (PRD "Users and permissions"). A rename is a display change: the dialog says in
 * words that an existing product's SKU is not rewritten, because the SKU embeds the letters the
 * category had when the product was created (PRD §1.6, spec §2). §7 defines no restore route, so
 * the list shows archived rows too — hiding one would make it unreachable forever.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { ConfirmDialog } from "../sale/ConfirmDialog";
import {
  archiveCategory,
  createCategory,
  fetchCategories,
  renameCategory,
  type Category,
} from "./api";

export function CategoriesDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  const titleId = useId();
  const categories = useResourceQuery("categories", () => fetchCategories("all"));

  const [name, setName] = useState("");
  const [renaming, setRenaming] = useState<Category | null>(null);
  const [renameName, setRenameName] = useState("");
  const [archiving, setArchiving] = useState<Category | null>(null);

  function changed(): void {
    void invalidateResources(queryClient, "categories", "products");
  }

  const create = useMutation({
    mutationFn: () => createCategory(name.trim(), crypto.randomUUID()),
    onSuccess: () => {
      setName("");
      changed();
    },
  });
  const rename = useMutation({
    mutationFn: () => {
      if (renaming === null) {
        throw new Error("no category is being renamed");
      }
      return renameCategory(renaming.id, renameName.trim());
    },
    onSuccess: () => {
      setRenaming(null);
      setRenameName("");
      changed();
    },
  });
  const archive = useMutation({
    mutationFn: (category: Category) => archiveCategory(category.id, crypto.randomUUID()),
    onSuccess: () => {
      setArchiving(null);
      changed();
    },
  });

  const createError = create.error ? presentApiError(create.error) : null;
  const renameError = rename.error ? presentApiError(rename.error) : null;
  const archiveError = archive.error ? presentApiError(archive.error) : null;
  const nameProps = createError ? inputErrorProps(createError, "name") : { error: false };
  const renameProps = renameError ? inputErrorProps(renameError, "name") : { error: false };

  return (
    <>
      <Dialog
        open={open}
        onClose={onClose}
        fullWidth
        maxWidth="md"
        aria-labelledby={titleId}
        data-testid="categories-dialog"
      >
        <DialogTitle id={titleId}>Categories</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Renaming a category never changes an existing product&apos;s SKU: the code keeps the
            letters it was created with.
          </Typography>

          <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ mb: 2 }}>
            <UppercaseTextField
              name="category"
              label="New category"
              size="small"
              value={name}
              onValueChange={setName}
              {...nameProps}
              sx={{ minWidth: 240 }}
              data-testid="category-create-name"
            />
            <Button
              variant="contained"
              size="small"
              disabled={create.isPending || name.trim() === ""}
              onClick={() => create.mutate()}
              data-testid="category-create"
            >
              Create category
            </Button>
          </Stack>
          {createError?.surface === "inline" || createError?.surface === "fields" ? (
            <ErrorSurface presented={createError} />
          ) : null}

          {categories.data === undefined ? (
            categories.isPending ? (
              <Skeleton variant="rounded" height={120} />
            ) : (
              <ErrorPanel error={categories.error} onRetry={() => void categories.refetch()} />
            )
          ) : (
            <Paper variant="outlined">
              <Table size="small" aria-label="Categories">
                <TableHead>
                  <TableRow>
                    <TableCell>Name</TableCell>
                    <TableCell>Status</TableCell>
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {categories.data.results.map((category) => (
                    <TableRow key={category.id} data-testid={`category-row-${category.id}`}>
                      <TableCell>{category.name}</TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          label={category.is_archived ? "Archived" : "Active"}
                          color={category.is_archived ? "default" : "success"}
                        />
                      </TableCell>
                      <TableCell align="right">
                        <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                          <Button
                            size="small"
                            onClick={() => {
                              setRenaming(category);
                              setRenameName(category.name);
                              rename.reset();
                            }}
                            data-testid={`category-rename-${category.id}`}
                          >
                            Rename
                          </Button>
                          <Button
                            size="small"
                            color="error"
                            disabled={category.is_archived}
                            onClick={() => {
                              setArchiving(category);
                              archive.reset();
                            }}
                            data-testid={`category-archive-${category.id}`}
                          >
                            Archive
                          </Button>
                        </Stack>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {categories.data.results.length === 0 ? (
                <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>
                  No categories yet.
                </Typography>
              ) : null}
            </Paper>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={onClose}>Close</Button>
        </DialogActions>
      </Dialog>

      <Dialog
        open={renaming !== null}
        onClose={() => setRenaming(null)}
        maxWidth="xs"
        fullWidth
        aria-labelledby={`${titleId}-rename`}
        data-testid="category-rename-dialog"
      >
        <DialogTitle id={`${titleId}-rename`}>Rename category</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>
            Renaming a category never rewrites a SKU. Existing products keep the code they were
            created with; only the category&apos;s display name changes.
          </DialogContentText>
          {renameError?.surface === "inline" ? <ErrorSurface presented={renameError} /> : null}
          <UppercaseTextField
            name="category"
            label="Category name"
            size="small"
            fullWidth
            value={renameName}
            onValueChange={setRenameName}
            {...renameProps}
            data-testid="category-rename-name"
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRenaming(null)} disabled={rename.isPending}>
            Cancel
          </Button>
          <Button
            variant="contained"
            disabled={rename.isPending || renameName.trim() === ""}
            onClick={() => rename.mutate()}
            data-testid="category-rename-confirm"
          >
            Rename
          </Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={archiving !== null}
        title={`Archive ${archiving?.name ?? ""}`}
        message="An archived category stays on the products that already use it, but cannot be chosen for a new product. It is never deleted."
        confirmLabel={archive.isPending ? "Archiving…" : "Archive"}
        onConfirm={() => {
          if (archiving !== null) {
            archive.mutate(archiving);
          }
        }}
        onClose={() => setArchiving(null)}
      />
      {archiving !== null && archiveError?.surface === "inline" ? (
        <Alert severity="error" role="alert" sx={{ mt: 1 }} data-testid="category-archive-error">
          {archiveError.message}
        </Alert>
      ) : null}
    </>
  );
}
