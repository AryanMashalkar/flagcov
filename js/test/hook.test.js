import { readFileSync, rmSync } from 'node:fs';
import { InMemoryProvider, OpenFeature } from '@openfeature/server-sdk';
import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { OFF, clearRecords, flagOverride, getRecords, installFlagCov, setCurrentTest, writeEvaluations } from '../src/index.js';

const FLAGS = {
  checkout_flow: { variants: { classic: 'classic', one_page: 'one_page', express: 'express' }, defaultVariant: 'classic', disabled: false },
  dark_mode: { variants: { on: true, off: false }, defaultVariant: 'on', disabled: false },
  free_shipping_threshold: { variants: { v: 499 }, defaultVariant: 'v', disabled: false },
};

beforeAll(async () => {
  installFlagCov(OpenFeature, { writeOnExit: false });
  installFlagCov(OpenFeature, { writeOnExit: false }); // idempotent
  await OpenFeature.setProviderAndWait(new InMemoryProvider(FLAGS));
});
afterEach(() => clearRecords());

describe('FlagCovHook', () => {
  it('records flag, value, type, variant, identity and traits', async () => {
    setCurrentTest('hook.test.js::records');
    const client = OpenFeature.getClient();
    const ctx = { targetingKey: 'user-1', plan: 'enterprise', nested: { ignored: true } };
    expect(await client.getStringValue('checkout_flow', 'classic', ctx)).toBe('classic');
    expect(await client.getBooleanValue('dark_mode', false)).toBe(true);
    expect(await client.getNumberValue('free_shipping_threshold', 999)).toBe(499);
    const [r1, r2, r3] = getRecords();
    expect(r1).toMatchObject({ flag: 'checkout_flow', value: 'classic', value_type: 'string', variant: 'classic', targeting_key: 'user-1', traits: { plan: 'enterprise' }, source: 'openfeature-js', test: 'hook.test.js::records' });
    expect(r1.traits).not.toHaveProperty('nested');
    expect(r2).toMatchObject({ flag: 'dark_mode', value: true, value_type: 'boolean' });
    expect(r3).toMatchObject({ flag: 'free_shipping_threshold', value: 499, value_type: 'float' });
  });

  it('records the code default for unknown flags', async () => {
    await OpenFeature.getClient().getBooleanValue('recommendation_v2', false);
    expect(getRecords()[0]).toMatchObject({ flag: 'recommendation_v2', value: false, default_value: false });
  });
});

describe('flagOverride', () => {
  it('forces a variant and restores the provider', async () => {
    const client = OpenFeature.getClient();
    const restore = flagOverride(OpenFeature, { checkout_flow: 'express' });
    expect(await client.getStringValue('checkout_flow', 'classic')).toBe('express');
    restore();
    expect(await client.getStringValue('checkout_flow', 'classic')).toBe('classic');
  });

  it('OFF serves the code default (kill-switch path)', async () => {
    const restore = flagOverride(OpenFeature, { checkout_flow: OFF });
    expect(await OpenFeature.getClient().getStringValue('checkout_flow', 'fallback')).toBe('fallback');
    expect(getRecords()[0]).toMatchObject({ reason: 'DISABLED', value: 'fallback' });
    restore();
  });
});

describe('writeEvaluations', () => {
  it('writes the FlagCov schema and clears', async () => {
    await OpenFeature.getClient().getStringValue('checkout_flow', 'classic');
    const file = writeEvaluations('.flagcov-test');
    const data = JSON.parse(readFileSync(file, 'utf8'));
    expect(Object.keys(data[0]).sort()).toEqual(['default_value', 'flag', 'reason', 'source', 'targeting_key', 'test', 'traits', 'value', 'value_type', 'variant']);
    expect(getRecords()).toHaveLength(0);
    expect(writeEvaluations('.flagcov-test')).toBeNull();
    rmSync('.flagcov-test', { recursive: true, force: true });
  });
});
