// The JS shop's existing tests: green, and blind to the 10% express variant (same story as the Python demo).
import { InMemoryProvider, OpenFeature } from '@openfeature/server-sdk';
import { flagOverride } from 'flagcov-openfeature';
import { beforeAll, describe, expect, it } from 'vitest';
import { checkout, homepage } from './shop.js';

// What production serves comes from Flagsmith; in unit tests the team uses an in-memory provider.
beforeAll(async () => {
  await OpenFeature.setProviderAndWait(new InMemoryProvider({
    checkout_flow: { variants: { classic: 'classic' }, defaultVariant: 'classic', disabled: false },
    free_shipping_threshold: { variants: { v: 499 }, defaultVariant: 'v', disabled: false },
    dark_mode: { variants: { on: true, off: false }, defaultVariant: 'on', disabled: false },
    new_search: { variants: { on: true, off: false }, defaultVariant: 'off', disabled: false },
  }));
});

describe('checkout', () => {
  it('classic checkout', async () => {
    const restore = flagOverride(OpenFeature, { checkout_flow: 'classic' });
    expect(await checkout(650, 'user-1')).toEqual({ flow: 'classic', steps: 3, shipping: 0, etaDays: 4, total: 650 });
    restore();
  });

  it('one-page checkout', async () => {
    const restore = flagOverride(OpenFeature, { checkout_flow: 'one_page' });
    expect((await checkout(650, 'user-2')).steps).toBe(1);
    restore();
  });

  it('small carts pay shipping', async () => {
    expect((await checkout(200, 'user-3')).shipping).toBe(49);
  });
});

describe('homepage', () => {
  it('dark theme', async () => {
    expect((await homepage('user-1')).theme).toBe('dark');
  });
});
