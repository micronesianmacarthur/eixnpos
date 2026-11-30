// @vitest-environment jsdom
/**
 * Behavioural tests for the first-run Business Information form's timezone
 * selector (task t_dfa2cde4).
 *
 * The form is what a manager sees on the dashboard before the shop is set up.
 * These tests pin that it loads the stored zone, offers the IANA list, and
 * saves the selection through `POST /api/business/` — including the invariant
 * that the displayed `UTC` option is sent as `''` (blank means UTC).
 *
 * `apiFetch` is mocked; no network is touched.
 */
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

import { apiFetch } from '../../src/api';
import BusinessInfoForm from '../../src/BusinessInfoForm';

vi.mock('../../src/api', () => ({
  apiFetch: vi.fn(),
  ApiError: class ApiError extends Error {
    status = 0;
    data: unknown = null;
  },
}));
const mockedFetch = vi.mocked(apiFetch);

type Handler = (init?: RequestInit) => unknown | Promise<unknown>;

function routeApi(handlers: Record<string, Handler>) {
  mockedFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const match = Object.keys(handlers).find((key) => url.startsWith(key));
    if (!match) throw new Error(`Unexpected apiFetch in test: ${url}`);
    return handlers[match](init);
  });
}

function renderForm() {
  return render(
    <MemoryRouter>
      <BusinessInfoForm />
    </MemoryRouter>,
  );
}

const timezoneSelect = () => screen.getByLabelText('Timezone:');

beforeEach(() => {
  mockedFetch.mockReset();
});

afterEach(() => {
  cleanup();
});

describe('BusinessInfoForm timezone', () => {
  it('loads the stored timezone and offers IANA zones', async () => {
    routeApi({
      '/api/business/': () => ({
        company_name: 'Corner Shop',
        phone: '555-0100',
        email: 'shop@example.com',
        timezone: 'Europe/Berlin',
      }),
    });

    renderForm();

    await waitFor(() => expect(screen.getByLabelText('Company Name:')).toHaveValue('Corner Shop'));
    const select = timezoneSelect();
    expect(select).toHaveValue('Europe/Berlin');
    const options = within(select).getAllByRole('option');
    expect(options.length).toBeGreaterThan(100);
    expect(options[0]).toHaveValue('UTC');
    expect(within(select).getByRole('option', { name: 'Australia/Sydney' })).toBeInTheDocument();
    expect(screen.getByText(/Business day and receipt timestamps use this timezone/)).toBeInTheDocument();
  });

  it('shows UTC for an unset timezone and submits the chosen zone', async () => {
    const posts: unknown[] = [];
    routeApi({
      '/api/business/': (init) => {
        if (init?.method === 'POST') {
          posts.push(JSON.parse(String(init.body)));
          return { company_name: 'Corner Shop' };
        }
        return {
          company_name: 'Corner Shop',
          phone: '555-0100',
          email: 'shop@example.com',
          timezone: '',
        };
      },
    });

    renderForm();
    await waitFor(() => expect(screen.getByLabelText('Company Name:')).toHaveValue('Corner Shop'));
    // Blank on the server means UTC, and the control says so explicitly.
    expect(timezoneSelect()).toHaveValue('UTC');

    await userEvent.selectOptions(timezoneSelect(), 'America/Los_Angeles');
    await userEvent.click(screen.getByRole('button', { name: 'Save Business Info' }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      company_name: 'Corner Shop',
      phone: '555-0100',
      email: 'shop@example.com',
      timezone: 'America/Los_Angeles',
    });
  });

  it('submits UTC as the empty-string invariant when left untouched', async () => {
    const posts: unknown[] = [];
    routeApi({
      '/api/business/': (init) => {
        if (init?.method === 'POST') {
          posts.push(JSON.parse(String(init.body)));
          return {};
        }
        return {
          company_name: 'Corner Shop',
          phone: '555-0100',
          email: 'shop@example.com',
          timezone: 'UTC',
        };
      },
    });

    renderForm();
    await waitFor(() => expect(screen.getByLabelText('Company Name:')).toHaveValue('Corner Shop'));

    await userEvent.click(screen.getByRole('button', { name: 'Save Business Info' }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ timezone: '' });
  });
});
