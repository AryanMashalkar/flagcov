# flagcov-openfeature

Records every feature-flag evaluation your **JavaScript / TypeScript** tests make, so
[FlagCov](https://github.com/AryanMashalkar/flagcov) can tell you which Flagsmith flag states production
serves that no test ever ran. It's an OpenFeature hook, so it works with any provider: Flagsmith,
`InMemoryProvider`, or your own.

## Vitest

```js
// vitest.config.js
import { defineConfig } from 'vitest/config';
export default defineConfig({ test: { setupFiles: ['flagcov-openfeature/vitest'] } });
```

Run your tests as usual. Evaluations land in `.flagcov/evaluations-js-*.json`, one file per worker.

## Any other runner (Jest, Mocha, node:test, ...)

```js
import { OpenFeature } from '@openfeature/server-sdk';
import { installFlagCov } from 'flagcov-openfeature';
installFlagCov(OpenFeature); // writes .flagcov/evaluations-js-*.json when the process exits
```

## Report

```bash
pip install flagcov
flagcov report --env environment.json --evaluations .flagcov --scan src
# Python and JS in one report:
flagcov report --env environment.json --evaluations .flagcov --evaluations web/.flagcov
```

## Force a flag state in a test

```js
import { flagOverride, OFF } from 'flagcov-openfeature';

const restore = flagOverride(OpenFeature, { checkout_flow: 'express' });
// ... exercise the express checkout ...
restore();

flagOverride(OpenFeature, { checkout_flow: OFF }); // the kill-switch path (code default)
```

A complete example lives in [`examples/js_shop`](../examples/js_shop).
