"""The one-origin shell: Django serves the built SPA beside the API (ADR 0014, frontend.md §1-§3).

The card's acceptance, as tests:

- **`/` and a deep client route return the SPA** — the collected `index.html`, byte for byte, and
  every area of frontend.md §2 is addressable by URL;
- **an unknown `/api/…` path returns the API's 404 envelope**, never the app shell (ADR 0014 §5);
- **the CSP from base.md "Theme" rides every HTML response** and nothing else, so an added external
  dependency fails loudly on the shop's network (frontend.md §8, deployment.md §5);
- **a missing build says so** instead of answering a blank 404 that looks like a typo.

The tests override `SPA_INDEX_FILE` with a temporary shell: the suite must not depend on somebody
having run `npm run build`, and the fallback's behaviour is the thing under test.
"""

from __future__ import annotations

import itertools

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.test import Client
from django.urls import reverse

from eixnpos.middleware import ADMIN_CONTENT_SECURITY_POLICY, CONTENT_SECURITY_POLICY

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)

SHELL = (
    '<!doctype html><html lang="en"><head><title>Point of Sale</title>'
    '<script type="module" src="/static/assets/index-abc.js"></script>'
    '<link rel="stylesheet" href="/static/assets/index-abc.css"></head>'
    '<body><div id="root"></div></body></html>'
)

#: One sample of every path in frontend.md §2, with the params filled in.
AREA_PATHS = (
    "/login",
    "/change-password",
    "/dashboard",
    "/sale",
    "/sales-manager",
    "/inventory",
    "/inventory/products/12",
    "/inventory/receive",
    "/repack",
    "/opening-stock",
    "/inventory/adjustments",
    "/inventory/adjustments/report",
    "/inventory/adjustments/7",
    "/suppliers",
    "/customers",
    "/customers/9",
    "/users",
    "/settings",
    "/close",
    "/receipt/S-000012",
    "/403",
)


def make_user(role: str = "MANAGER") -> User:
    number = next(_seq)
    return User.objects.create(
        username=f"shell{number}",
        display_name=f"SHELL {number}",
        role=role,
        password=make_password("correct horse"),
        is_staff=role == "ADMIN",
    )


@pytest.fixture
def shell_file(tmp_path):
    path = tmp_path / "index.html"
    path.write_text(SHELL, encoding="utf-8")
    return path


@pytest.fixture
def browser(shell_file, settings):
    """A signed-in staff client, pointed at the temporary build."""
    settings.SPA_INDEX_FILE = shell_file
    client = Client()
    client.force_login(make_user())
    return client


def test_the_root_returns_the_built_shell(browser):
    response = browser.get("/")

    assert response.status_code == 200
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert response.content.decode() == SHELL


def test_the_shell_is_revalidated_rather_than_cached(browser):
    """Its asset names are content-hashed, so the HTML must never be cached stale."""
    assert browser.get("/")["Cache-Control"] == "no-cache"


@pytest.mark.parametrize("path", AREA_PATHS)
def test_every_area_of_the_route_table_is_addressable_by_url(browser, path):
    response = browser.get(path)

    assert response.status_code == 200
    assert response.content.decode() == SHELL


@pytest.mark.parametrize("path", ["/no-such-screen", "/inventory/products", "/receipt/"])
def test_an_address_that_is_not_a_screen_still_gets_the_shell(browser, path):
    """The `*` not-found route is the SPA's own screen, so the server must not 404 first."""
    response = browser.get(path)

    assert response.status_code == 200
    assert response.content.decode() == SHELL


@pytest.mark.parametrize(
    "path", ["/api/nope", "/api/there/is/no/such/route", "/api/session/nope", "/api/"]
)
def test_an_unknown_api_path_answers_the_api_404_envelope(browser, path):
    response = browser.get(path)

    assert response.status_code == 404
    assert response["Content-Type"] == "application/json"
    assert response.json() == {"error": {"code": "not_found", "message": "Not found."}}


def test_an_unknown_api_path_never_returns_the_app_shell(browser):
    body = browser.get("/api/nope").content.decode()

    assert 'id="root"' not in body
    assert "<!doctype html>" not in body.lower()


def test_an_anonymous_api_request_is_refused_before_the_404(client):
    """The session gate runs first (users.md §3) and it too answers an envelope, never the shell."""
    response = client.get("/api/nope")

    assert response.status_code == 401
    assert response["Content-Type"] == "application/json"
    assert response.json()["error"]["code"] == "not_authenticated"


def test_the_html_response_carries_the_csp_from_the_theme_decision(browser):
    response = browser.get("/")

    assert response["Content-Security-Policy"] == (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
        "img-src 'self' data:; connect-src 'self'"
    )
    assert response["Content-Security-Policy"] == CONTENT_SECURITY_POLICY


def test_the_admin_keeps_its_inline_scripts_under_the_same_policy(client):
    """Django's change forms ship inline `<script>` blocks, so only `/admin/` gets the allowance."""
    response = client.get("/admin/login/")

    assert response.status_code == 200
    policy = response["Content-Security-Policy"]
    assert policy.startswith(CONTENT_SECURITY_POLICY)
    assert policy == ADMIN_CONTENT_SECURITY_POLICY
    assert "script-src 'self' 'unsafe-inline'" in policy


def test_a_json_response_is_not_given_a_csp(client):
    response = client.get(reverse("healthz"))

    assert response.status_code == 200
    assert "Content-Security-Policy" not in response


def test_a_missing_build_is_a_clear_503_rather_than_a_blank_404(settings, tmp_path):
    settings.SPA_INDEX_FILE = tmp_path / "not-built" / "index.html"
    client = Client()
    client.force_login(make_user())

    response = client.get("/")

    assert response.status_code == 503
    assert "npm run build" in response.content.decode()


def test_an_anonymous_deep_link_is_sent_to_the_sign_in_screen(client, shell_file, settings):
    """The server refuses first; the shell's own guard repeats it for a session that ends later."""
    settings.SPA_INDEX_FILE = shell_file

    response = client.get("/inventory/products/12")

    assert response.status_code == 302
    assert response["Location"] == "/login?returnTo=%2Finventory%2Fproducts%2F12&reason=signed_out"
