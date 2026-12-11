import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";

/**
 * A route that exists and is guarded, whose screen belongs to a later card.
 *
 * The shell card owns the frame, the route table and the guards; the screens are built against
 * their own PRDs and specs, and this note is what a reviewer sees in the meantime instead of a
 * blank page or a fabricated UI.
 */
export function ScreenPlaceholder({ screen, owner }: { screen: string; owner: string }) {
  return (
    <Stack spacing={2}>
      <Typography variant="h4" component="h1">
        {screen}
      </Typography>
      <Card>
        <CardContent>
          <Stack spacing={1}>
            <Typography variant="subtitle1">This screen is not built yet</Typography>
            <Typography variant="body2" color="text.secondary">
              The route, its guard and the app frame are in place. The screen itself is built
              against {owner}.
            </Typography>
          </Stack>
        </CardContent>
      </Card>
    </Stack>
  );
}
