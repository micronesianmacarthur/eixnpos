/**
 * `/settings` — App Settings (app-settings PRD §4, UI/UX; spec §5, §6).
 *
 * Tabs are role-filtered and deep-linkable by hash (`#tax`), keyboard navigable as a tablist, and
 * each is one independent form with its own save — switching tabs never saves implicitly. A tab
 * with unsaved changes asks first, with **Stay** as the default action.
 *
 * A manager's Localisation and Tax tabs are read-only (`canWriteTab`); Denominations is absent for
 * a manager entirely. "Go to Admin backend" is an `<a>` for admins only, with `rel="noopener"`.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Tab from "@mui/material/Tab";
import Tabs from "@mui/material/Tabs";
import Typography from "@mui/material/Typography";
import { useCallback, useState } from "react";
import { useLocation, useNavigate } from "react-router";

import { useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { fetchFirstRun } from "./api";
import { BackupsTab } from "./BackupsTab";
import { BusinessTab } from "./BusinessTab";
import { DefaultsTab } from "./DefaultsTab";
import { DenominationsTab } from "./DenominationsTab";
import { FirstRunCard } from "./FirstRunCard";
import { InterfaceTab } from "./InterfaceTab";
import { LocalisationTab } from "./LocalisationTab";
import { SecurityTab } from "./SecurityTab";
import { TAB_LABEL, tabFromHash, tabsFor, type SettingsTab } from "./settingsRules";
import { TaxTab } from "./TaxTab";

export function SettingsScreen() {
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : undefined;
  const location = useLocation();
  const navigate = useNavigate();
  const firstRun = useResourceQuery("settingsFirstRun", fetchFirstRun);

  const allowed = tabsFor(role);
  const active = tabFromHash(location.hash, role);
  const [dirty, setDirty] = useState(false);
  const [pending, setPending] = useState<SettingsTab | null>(null);
  const reportDirty = useCallback((next: boolean) => setDirty(next), []);

  function goTo(tab: SettingsTab): void {
    if (tab === active) {
      return;
    }
    if (dirty) {
      setPending(tab);
      return;
    }
    navigate(`#${tab}`);
  }

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            App Settings
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The shop&apos;s identity, localisation, tax, defaults and operations. Each tab saves on
            its own.
          </Typography>
        </Stack>
        {role === "ADMIN" ? (
          <Button component="a" href="/admin/" target="_blank" rel="noopener" data-testid="settings-admin-link">
            Go to Admin backend
          </Button>
        ) : null}
      </Stack>

      {firstRun.data?.banner === true ? (
        <Alert severity="info" data-testid="settings-banner">
          The shop still uses the default business name. Set the business info so receipts and the
          close report print the real name.
        </Alert>
      ) : null}

      <FirstRunCard role={role} />

      <Paper square data-testid="settings-tabs">
        <Tabs
          value={active}
          onChange={(_event, value: string) => goTo(value as SettingsTab)}
          variant="scrollable"
          scrollButtons="auto"
          aria-label="App Settings tabs"
          data-testid="settings-tablist"
        >
          {allowed.map((tab) => (
            <Tab
              key={tab}
              value={tab}
              label={TAB_LABEL[tab]}
              id={`settings-tab-${tab}`}
              aria-controls={`settings-panel-${tab}`}
              data-testid={`settings-tab-button-${tab}`}
            />
          ))}
        </Tabs>
      </Paper>

      <div role="tabpanel" id={`settings-panel-${active}`} aria-labelledby={`settings-tab-${active}`}>
        {active === "business" ? <BusinessTab role={role} onDirtyChange={reportDirty} /> : null}
        {active === "localisation" ? (
          <LocalisationTab role={role} onDirtyChange={reportDirty} />
        ) : null}
        {active === "tax" ? <TaxTab role={role} onDirtyChange={reportDirty} /> : null}
        {active === "defaults" ? <DefaultsTab onDirtyChange={reportDirty} /> : null}
        {active === "interface" ? <InterfaceTab onDirtyChange={reportDirty} /> : null}
        {active === "security" ? <SecurityTab onDirtyChange={reportDirty} /> : null}
        {active === "backups" ? <BackupsTab role={role} onDirtyChange={reportDirty} /> : null}
        {active === "denominations" && role === "ADMIN" ? (
          <DenominationsTab role={role} onDirtyChange={reportDirty} />
        ) : null}
      </div>

      <Dialog
        open={pending !== null}
        onClose={() => setPending(null)}
        maxWidth="xs"
        fullWidth
        aria-labelledby="settings-unsaved-title"
        data-testid="settings-unsaved-dialog"
      >
        <DialogTitle id="settings-unsaved-title">Unsaved changes</DialogTitle>
        <DialogContent>
          <DialogContentText>
            This tab has changes that are not saved. Switching tabs now discards them.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPending(null)} autoFocus data-testid="settings-unsaved-stay">
            Stay
          </Button>
          <Button
            color="error"
            onClick={() => {
              const next = pending;
              setPending(null);
              setDirty(false);
              if (next !== null) {
                navigate(`#${next}`);
              }
            }}
            data-testid="settings-unsaved-discard"
          >
            Discard changes
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
