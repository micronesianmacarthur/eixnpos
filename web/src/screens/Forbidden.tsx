import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { Link } from "react-router";

import { DASHBOARD_PATH } from "../auth/guards";

/**
 * `/403` and the role gate's answer to a direct URL the caller's role cannot open
 * (base.md "Navigation", frontend.md §2-§3). The wording is the §4 error table's 403 line, so the
 * page and the inline refusal say the same thing.
 */
export function Forbidden() {
  return (
    <Box
      component="main"
      sx={{ display: "grid", placeItems: "center", px: 3, py: 8, minHeight: "60vh" }}
    >
      <Stack spacing={2} sx={{ alignItems: "center", maxWidth: 440, textAlign: "center" }}>
        <Typography variant="overline" color="text.secondary">
          403
        </Typography>
        <Typography variant="h4" component="h1">
          You are not allowed to do that
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Your role does not cover this area. If it should, ask a manager to change your role.
        </Typography>
        <Button component={Link} to={DASHBOARD_PATH} variant="contained">
          Back to the dashboard
        </Button>
      </Stack>
    </Box>
  );
}
