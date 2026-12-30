import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const mobileInboxSource = await readFile(
  new URL('../src/MobileInboxView.tsx', import.meta.url),
  'utf8',
);

test('manual catch-up continues until every server-selected conversation is processed', () => {
  assert.match(mobileInboxSource, /while \(true\)[\s\S]*if \(!result\.processed\) break/);
  assert.match(mobileInboxSource, /if \(remaining === 0\) break/);
  assert.doesNotMatch(mobileInboxSource, /(?:batch|safety)Limit\s*=\s*\d+/);
  assert.doesNotMatch(mobileInboxSource, /Catch-up paused after/);
});
