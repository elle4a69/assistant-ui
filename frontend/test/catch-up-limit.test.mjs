import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const mobileInboxSource = await readFile(
  new URL('../src/MobileInboxView.tsx', import.meta.url),
  'utf8',
);

test('manual catch-up processes the complete server-selected day window', () => {
  assert.match(mobileInboxSource, /while \(true\)/);
  assert.doesNotMatch(mobileInboxSource, /(?:batch|safety)Limit\s*=/);
  assert.doesNotMatch(mobileInboxSource, /Catch-up paused after/);
});
