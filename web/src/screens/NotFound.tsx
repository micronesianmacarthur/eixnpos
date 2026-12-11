import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { Link } from "react-router";

import { DASHBOARD_PATH } from "../auth/guards";

/** The `*` route (frontend.md §2). A typo in the address bar is not a lost session. */
export function NotFound() {
  return (
    <Box
      component="main"
      sx={{
        display: "grid",
        placeItems: "center",
        px: 3,
        py: 8,
        minHeight: "100vh",
        bgcolor: "background.default",
      }}
    >
      <Stack spacing={2} sx={{ alignItems: "center", maxWidth: 440, textAlign: "center" }}>
        <Typography variant="overline" color="text.secondary">
          404
        </Typography>
        <Typography variant="h4" component="h1">
          Page not found
        </Typography>
        <Typography variant="body2" color="text.secondary">
          There is no screen at this address.
        </Typography>
        <Button component={Link} to={DASHBOARD_PATH} variant="contained">
          Back to the dashboard
        </Button>
      </Stack>
    </Box>
  );
}
