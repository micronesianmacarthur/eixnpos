import Box from "@mui/material/Box";
import CircularProgress from "@mui/material/CircularProgress";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import type { ReactNode } from "react";

/**
 * The shell's own waiting and failure states. They live outside the app frame because they render
 * while the frame has no session to draw (frontend.md §7: states are designed, not a bare spinner).
 */
export function FullPageNotice({
  title,
  message,
  action,
}: {
  title: string;
  message: string;
  action?: ReactNode;
}) {
  return (
    <Box
      component="main"
      sx={{
        minHeight: "100vh",
        display: "grid",
        placeItems: "center",
        px: 3,
        bgcolor: "background.default",
      }}
    >
      <Stack spacing={2} sx={{ alignItems: "center", maxWidth: 420, textAlign: "center" }}>
        <CircularProgress size={24} aria-hidden />
        <Typography variant="h5" component="h1">
          {title}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {message}
        </Typography>
        {action}
      </Stack>
    </Box>
  );
}
