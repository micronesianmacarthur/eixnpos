"""Cross-stack contract tests for the global On Account Limit.

The Settings > Customers tab (SettingsPage.tsx + customerSettings.ts) and the
New Customer pre-fill (CustomersPage.tsx) talk to the backend through
GET/PATCH /api/settings/customers/. Each side was built from the same agreed
contract, but nothing previously forced the two source trees to stay in sync:
the frontend constants, error strings and payload key are free to drift from
the backend service while every mocked test stays green.

These tests read the frontend sources and pin them to the backend constants,
so any divergence fails here with a message naming both sides. They are
intentionally source-level (not e2e): they must run in the standard Django
test run with no browser, and they must fail on either side's drift.
"""

import re
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase

from business.services import (
    DEFAULT_ON_ACCOUNT_LIMIT,
    DEFAULT_ON_ACCOUNT_LIMIT_KEY,
    MAX_ON_ACCOUNT_LIMIT,
    MIN_ON_ACCOUNT_LIMIT,
    ON_ACCOUNT_LIMIT_DECIMAL_PLACES,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
FRONTEND_SRC = BACKEND_DIR.parent / 'frontend' / 'src'

CUSTOMER_SETTINGS_TS = FRONTEND_SRC / 'customerSettings.ts'
SETTINGS_PAGE_TSX = FRONTEND_SRC / 'SettingsPage.tsx'
CUSTOMERS_PAGE_TSX = FRONTEND_SRC / 'CustomersPage.tsx'
CUSTOMERS_MODELS_PY = BACKEND_DIR / 'customers' / 'models.py'


def read(path: Path) -> str:
    text = path.read_text(encoding='utf-8')
    assert text, 'expected a non-empty {}'.format(path)
    return text


def exported_number(text: str, name: str) -> Decimal:
    """Pull the literal of ``export const NAME = <number>;`` out of the source."""
    match = re.search(
        r'export const {} = ([0-9][0-9_.]*);'.format(re.escape(name)),
        text,
    )
    assert match, 'frontend/src/customerSettings.ts no longer exports {}'.format(name)
    return Decimal(match.group(1).replace('_', ''))


class OnAccountLimitConstantParityTests(SimpleTestCase):
    """The client-side bounds must equal the server-side bounds."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ts = read(CUSTOMER_SETTINGS_TS)

    def test_default_is_zero_on_both_sides(self):
        self.assertEqual(exported_number(self.ts, 'DEFAULT_ON_ACCOUNT_LIMIT'), 0)
        self.assertEqual(DEFAULT_ON_ACCOUNT_LIMIT, 0)

    def test_min_is_zero_on_both_sides(self):
        self.assertEqual(exported_number(self.ts, 'MIN_ON_ACCOUNT_LIMIT'), 0)
        self.assertEqual(MIN_ON_ACCOUNT_LIMIT, 0)

    def test_max_matches_the_backend_bound(self):
        self.assertEqual(
            exported_number(self.ts, 'MAX_ON_ACCOUNT_LIMIT'),
            MAX_ON_ACCOUNT_LIMIT,
            'frontend MAX_ON_ACCOUNT_LIMIT has drifted from '
            'business.services.MAX_ON_ACCOUNT_LIMIT',
        )

    def test_decimal_places_match(self):
        match = re.search(
            r'export const ON_ACCOUNT_LIMIT_DECIMAL_PLACES = (\d+);',
            self.ts,
        )
        assert match, 'frontend no longer exports ON_ACCOUNT_LIMIT_DECIMAL_PLACES'
        self.assertEqual(int(match.group(1)), ON_ACCOUNT_LIMIT_DECIMAL_PLACES)

    def test_max_leaves_room_for_the_customer_field(self):
        """The stored default must fit a customer on_account_limit column.

        Customer.on_account_limit is DecimalField(max_digits=12,
        decimal_places=2): 2 decimals + 10 integer digits = 12. If either the
        column shrinks or the global bound grows, a saved default can no longer
        be copied onto every customer row.
        """
        self.assertEqual(
            MAX_ON_ACCOUNT_LIMIT,
            Decimal('9999999999.99'),
            'business.services.MAX_ON_ACCOUNT_LIMIT no longer fits the '
            'customer on_account_limit column',
        )
        model_text = read(CUSTOMERS_MODELS_PY)
        self.assertIn('DecimalField(max_digits=12, decimal_places=2', model_text)


class OnAccountLimitMessageParityTests(SimpleTestCase):
    """The client's blocked-before-send messages must equal the server's."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ts = read(CUSTOMER_SETTINGS_TS)

    def test_range_error_matches(self):
        self.assertIn(
            'ON_ACCOUNT_LIMIT_RANGE_ERROR = `Enter an amount between '
            '${MIN_ON_ACCOUNT_LIMIT} and ${MAX_ON_ACCOUNT_LIMIT}.`',
            self.ts,
        )

    def test_decimals_error_matches(self):
        self.assertIn(
            'ON_ACCOUNT_LIMIT_DECIMALS_ERROR = `Enter an amount with at most '
            '${ON_ACCOUNT_LIMIT_DECIMAL_PLACES} decimal places.`',
            self.ts,
        )


class OnAccountLimitEndpointParityTests(SimpleTestCase):
    """Both pages and the backend must use the same path and payload key."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ts = read(CUSTOMER_SETTINGS_TS)
        cls.settings_page = read(SETTINGS_PAGE_TSX)
        cls.customers_page = read(CUSTOMERS_PAGE_TSX)

    def test_settings_tab_uses_the_agreed_path(self):
        self.assertIn(
            "'/api/settings/customers/'",
            self.settings_page,
            'the Settings tab no longer reads/writes /api/settings/customers/',
        )

    def test_new_customer_form_uses_the_agreed_path(self):
        self.assertIn(
            "'/api/settings/customers/'",
            self.customers_page,
            'the New Customer pre-fill no longer reads /api/settings/customers/',
        )

    def test_payload_key_is_agreed(self):
        self.assertEqual(DEFAULT_ON_ACCOUNT_LIMIT_KEY, 'default_on_account_limit')
        self.assertIn('default_on_account_limit', self.ts)
        self.assertIn('default_on_account_limit', self.settings_page)
        # The Settings tab sends the key; the New Customer form only reads it.
        self.assertIn(
            'JSON.stringify({ default_on_account_limit: parsed.value })',
            self.settings_page,
            'the Settings tab no longer sends the agreed PATCH payload',
        )

    def test_tab_sends_a_bare_json_number(self):
        """PATCH body must be a JSON number, not a string (frontend rule)."""
        self.assertNotIn(
            "JSON.stringify({ default_on_account_limit: String(parsed.value) })",
            self.settings_page,
        )

    def test_new_customer_form_consumes_the_shared_parser(self):
        self.assertIn('onAccountLimitFromSettings', self.customers_page)
        self.assertIn('formatOnAccountLimit', self.customers_page)


class OnAccountLimitFallbackParityTests(SimpleTestCase):
    """The advisory-default rules must survive refactors on either side."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customers_page = read(CUSTOMERS_PAGE_TSX)

    def test_load_failure_starts_from_the_exported_default(self):
        self.assertIn(
            'applyDefault(DEFAULT_ON_ACCOUNT_LIMIT)',
            self.customers_page,
            'a failed settings load must start the form from '
            'DEFAULT_ON_ACCOUNT_LIMIT, not a re-typed literal',
        )

    def test_prefill_only_seeds_the_enabled_toggle(self):
        self.assertIn(
            "current.allow_on_account_charge && current.on_account_limit === ''",
            self.customers_page,
            'the pre-fill must only run when on-account charging is on, and '
            'must leave a user-typed limit alone',
        )
        self.assertNotIn(
            'credit_limit',
            self.customers_page,
            'the retired credit_limit field must not survive the merge',
        )

    def test_toggle_on_uses_the_loaded_store_default(self):
        self.assertIn(
            'defaultLimitValue.current',
            self.customers_page,
            'turning Allow On Account Charge on must seed the limit from the '
            'store default the pre-fill loaded',
        )

    def test_open_edit_does_not_fetch_the_store_default(self):
        match = re.search(
            r'const openEdit = \(customer: Customer\) => \{(.*?)\n  \};',
            self.customers_page,
            re.DOTALL,
        )
        assert match, 'openEdit is no longer recognisable in CustomersPage.tsx'
        self.assertNotIn(
            'loadDefaultOnAccountLimit',
            match.group(1),
            'edit mode must keep the customer own limit; it must not fetch '
            'the store default',
        )
        self.assertIn('customer.on_account_limit', match.group(1))
