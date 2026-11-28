// flagcov-openfeature: record every feature-flag evaluation your JavaScript/TypeScript tests make,
// in the same evaluations.json schema the FlagCov analyzer (pip install flagcov) reads.
//
//   import { OpenFeature } from '@openfeature/server-sdk'   // or @openfeature/web-sdk
//   import { installFlagCov } from 'flagcov-openfeature'
//   installFlagCov(OpenFeature)                               // then, after the run:
//   flagcov report --env environment.json --evaluations .flagcov --scan src
//
// Vitest setup file that does this for you: 'flagcov-openfeature/vitest' (other runners: call installFlagCov in setup).
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

const records = [];
let currentTest = null;
let fileCounter = 0;

const VALUE_TYPES = { boolean: 'boolean', string: 'string', number: 'float', object: 'object' };

const plainTraits = (context) => {
  const out = {};
  for (const [k, v] of Object.entries(context || {})) {
    if (k === 'targetingKey') continue;
    if (['string', 'number', 'boolean'].includes(typeof v)) out[k] = v;
  }
  return out;
};

/** OpenFeature hook (works with the server and web SDKs, and any provider: Flagsmith, InMemory, ...). */
export class FlagCovHook {
  // `finally` (not `after`) so failed evaluations are recorded too, e.g. a flag that is
  // missing from Flagsmith falls back to the code default; that is exactly what FlagCov flags.
  finally(hookContext, details) {
    if (!details) return;
    records.push({
      flag: hookContext.flagKey,
      value: details.value,
      value_type: VALUE_TYPES[hookContext.flagValueType] || typeof details.value,
      variant: details.variant ?? null,
      reason: details.reason ?? null,
      default_value: hookContext.defaultValue ?? null,
      targeting_key: hookContext.context?.targetingKey ?? null,
      traits: plainTraits(hookContext.context),
      source: 'openfeature-js',
      test: currentTest,
    });
  }
}

export const getRecords = () => records.slice();
export const clearRecords = () => {
  records.length = 0;
};
export const setCurrentTest = (name) => {
  currentTest = name ?? null;
};

/** Write recorded evaluations to `<dir>/evaluations-js-<pid>-<n>.json`; returns the path (or null). */
export function writeEvaluations(dir = process.env.FLAGCOV_OUT || '.flagcov') {
  if (!records.length) return null;
  const out = resolve(dir);
  mkdirSync(out, { recursive: true });
  const file = join(out, `evaluations-js-${process.pid}-${fileCounter++}.json`);
  writeFileSync(file, JSON.stringify(records, null, 1));
  clearRecords();
  return file;
}

let installed = false;
/** Register the hook globally on an OpenFeature API object. Idempotent. */
export function installFlagCov(OpenFeature, { writeOnExit = true, dir } = {}) {
  if (!installed) {
    OpenFeature.addHooks(new FlagCovHook());
    if (writeOnExit) process.once('exit', () => writeEvaluations(dir));
    installed = true;
  }
  return OpenFeature;
}

/** Sentinel for "the flag is switched off" (kill-switch path), like flagcov.OFF in Python. */
export const OFF = Symbol.for('flagcov.off');

/**
 * Force flag values for a test on the current provider, without re-registering it.
 * Returns a restore() function. `OFF` serves the code default with reason DISABLED.
 */
export function flagOverride(OpenFeature, overrides, domain) {
  const provider = domain ? OpenFeature.getProvider(domain) : OpenFeature.getProvider();
  const methods = ['resolveBooleanEvaluation', 'resolveStringEvaluation', 'resolveNumberEvaluation', 'resolveObjectEvaluation'];
  const saved = [];
  for (const m of methods) {
    const original = provider[m];
    if (typeof original !== 'function') continue;
    saved.push([m, Object.prototype.hasOwnProperty.call(provider, m) ? original : undefined]);
    provider[m] = function (flagKey, defaultValue, ...rest) {
      if (Object.prototype.hasOwnProperty.call(overrides, flagKey)) {
        const v = overrides[flagKey];
        if (v === OFF) return { value: defaultValue, reason: 'DISABLED' };
        return { value: v, reason: 'STATIC', variant: 'flagcov-override' };
      }
      return original.call(this, flagKey, defaultValue, ...rest);
    };
  }
  return function restore() {
    for (const [m, original] of saved.reverse()) {
      if (original === undefined) delete provider[m];
      else provider[m] = original;
    }
  };
}
