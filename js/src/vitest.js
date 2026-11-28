// Vitest setup file: add `setupFiles: ['flagcov-openfeature/vitest']` to vitest.config.
// Records evaluations per test and writes them after each test file.
import { OpenFeature } from '@openfeature/server-sdk';
import { afterAll, beforeEach } from 'vitest';
import { installFlagCov, setCurrentTest, writeEvaluations } from './index.js';

installFlagCov(OpenFeature, { writeOnExit: false });
beforeEach((ctx) => setCurrentTest(ctx.task?.file?.name ? `${ctx.task.file.name}::${ctx.task.name}` : ctx.task?.name));
afterAll(() => {
  setCurrentTest(null);
  writeEvaluations();
});
