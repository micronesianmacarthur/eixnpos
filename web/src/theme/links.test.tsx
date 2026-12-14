import CssBaseline from "@mui/material/CssBaseline";
import Button from "@mui/material/Button";
import Typography from "@mui/material/Typography";
import { ThemeProvider } from "@mui/material/styles";
import { render, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { Link, MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { buildTheme, type ThemeMode } from "./index";

/**
 * frontend.md §7 "Links look like text" and base.md "Navigation" — one theme rule, so a content
 * link takes its row's text colour instead of a link blue, and a `Button component={Link}` keeps
 * the colour its component paints.
 *
 * jsdom applies the injected stylesheet and resolves `inherit`, so the resting colour and the
 * component colour are computed here. `:hover`, `:visited` and `:focus-visible` depend on browser
 * state jsdom does not model, so those three are proven by the rules the theme emits — the same
 * stylesheet the app runs — plus a manual check in the running app.
 */

/** jsdom serialises computed colours as `rgb(...)`; the palette is written in hex. */
function asRgb(hex: string): string {
  const value = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((offset) => parseInt(value.slice(offset, offset + 2), 16));
  return `rgb(${r}, ${g}, ${b})`;
}

function renderThemed(ui: ReactElement, mode: ThemeMode = "light") {
  const theme = buildTheme(mode);
  render(
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <MemoryRouter>{ui}</MemoryRouter>
    </ThemeProvider>,
  );
  return theme;
}

const CONTENT_LINK =
  'a:not([class*="MuiButton-root"]):not([class*="MuiIconButton-root"])';

/** The global rules the theme emitted for anchors, read back from the document's stylesheets. */
function anchorRules(): CSSStyleRule[] {
  const rules: CSSStyleRule[] = [];
  for (const sheet of Array.from(document.styleSheets)) {
    for (const rule of Array.from(sheet.cssRules)) {
      if (rule instanceof CSSStyleRule && rule.selectorText.includes(CONTENT_LINK)) {
        rules.push(rule);
      }
    }
  }
  return rules;
}

describe.each(["light", "dark"] as const)("a content link on the %s surfaces", (mode) => {
  it("takes the text colour of the row it sits in, with no underline", () => {
    renderThemed(
      <Typography component="p" color="text.secondary" data-testid="row">
        The address names a customer that does not exist.{" "}
        <Link to="/customers">Back to customers</Link>
      </Typography>,
      mode,
    );

    const row = screen.getByTestId("row");
    const link = screen.getByRole("link", { name: "Back to customers" });

    expect(getComputedStyle(link).color).toBe(getComputedStyle(row).color);
    // The browser's own `a:link { text-decoration: underline; color: LinkText }` loses to the rule.
    expect(getComputedStyle(link).textDecoration).toBe("none");
  });
});

describe("a MUI control rendered as a link", () => {
  it("keeps its component colour class and colour", () => {
    const theme = renderThemed(
      <Button component={Link} to="/sale" variant="contained">
        Ring a sale
      </Button>,
    );

    const button = screen.getByRole("link", { name: "Ring a sale" });

    // `a[class*="MuiButton-root"]` is excluded rather than outranked: the component class stays and
    // the button keeps the palette's contrast colour on its contained background.
    expect(button).toHaveClass("MuiButton-root");
    expect(getComputedStyle(button).color).toBe(asRgb(theme.palette.primary.contrastText));
  });
});

describe("the link rules the app ships", () => {
  it("underlines a hovered or keyboard-focused link in the palette's primary, and keeps the outline", () => {
    const theme = renderThemed(<Link to="/inventory">Inventory</Link>);
    const rules = anchorRules();

    const base = rules.find((rule) => rule.selectorText === CONTENT_LINK);
    const visited = rules.find((rule) => rule.selectorText === `${CONTENT_LINK}:visited`);
    const hover = rules.find((rule) => rule.selectorText.includes(`${CONTENT_LINK}:hover`));
    const focus = rules.find((rule) => rule.selectorText.includes(`${CONTENT_LINK}:focus-visible`));

    expect(base?.style.color).toBe("inherit");
    expect(base?.style.textDecoration).toBe("none");
    expect(visited?.style.color).toBe("inherit");

    for (const rule of [hover, focus]) {
      expect(rule?.style.color).toBe(asRgb(theme.palette.primary.main));
      expect(rule?.style.textDecoration).toBe("underline");
      // The app's focus-visible outline is the signal that stays; the underline is in addition.
      expect(rule?.style.outline).toBe("");
    }
  });
});
