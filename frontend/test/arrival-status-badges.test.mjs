import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const sourceUrl = new URL('../src/arrivalStatusBadges.ts', import.meta.url);
const source = await readFile(sourceUrl, 'utf8');
const transpiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`;
const { getArrivalStatusBadges } = await import(moduleUrl);

test('arrived + active (unacknowledged) shows ARRIVED alone with no duplicate lifecycle badge', () => {
  const result = getArrivalStatusBadges({
    status: 'active',
    activatedAt: '2026-12-15T01:00:00Z',
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.deepEqual(result.arrivedBadge, {
    label: 'ARRIVED',
    className: 'bg-emerald-100 text-emerald-700',
  });
  assert.equal(result.lifecycleBadge, null);
});

test('arrived + acknowledged shows ARRIVED and ACKNOWLEDGED', () => {
  const result = getArrivalStatusBadges({
    status: 'active',
    activatedAt: '2026-12-15T01:00:00Z',
    acknowledgedAt: '2026-12-15T01:01:00Z',
    isDeferred: false,
  });

  assert.deepEqual(result.arrivedBadge, {
    label: 'ARRIVED',
    className: 'bg-emerald-100 text-emerald-700',
  });
  assert.deepEqual(result.lifecycleBadge, {
    label: 'ACKNOWLEDGED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('arrived + closed shows ARRIVED and CLOSED', () => {
  const result = getArrivalStatusBadges({
    status: 'closed',
    activatedAt: '2026-12-15T01:00:00Z',
    acknowledgedAt: '2026-12-15T01:01:00Z',
    isDeferred: false,
  });

  assert.deepEqual(result.arrivedBadge, {
    label: 'ARRIVED',
    className: 'bg-emerald-100 text-emerald-700',
  });
  assert.deepEqual(result.lifecycleBadge, {
    label: 'CLOSED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('arrived + expired shows ARRIVED and EXPIRED', () => {
  const result = getArrivalStatusBadges({
    status: 'expired',
    activatedAt: '2026-12-15T01:00:00Z',
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.deepEqual(result.arrivedBadge, {
    label: 'ARRIVED',
    className: 'bg-emerald-100 text-emerald-700',
  });
  assert.deepEqual(result.lifecycleBadge, {
    label: 'EXPIRED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('arrived + deferred shows ARRIVED and WAITING (IN-ROOM DEFERRED)', () => {
  const result = getArrivalStatusBadges({
    status: 'active',
    activatedAt: '2026-12-15T01:00:00Z',
    acknowledgedAt: null,
    isDeferred: true,
  });

  assert.deepEqual(result.arrivedBadge, {
    label: 'ARRIVED',
    className: 'bg-emerald-100 text-emerald-700',
  });
  assert.deepEqual(result.lifecycleBadge, {
    label: 'WAITING (IN-ROOM DEFERRED)',
    className: 'bg-amber-100 text-amber-800',
  });
});

test('never arrived + invited shows only INVITED', () => {
  const result = getArrivalStatusBadges({
    status: 'invited',
    activatedAt: null,
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.equal(result.arrivedBadge, null);
  assert.deepEqual(result.lifecycleBadge, {
    label: 'INVITED',
    className: 'bg-amber-100 text-amber-700',
  });
});

test('never arrived + expired shows only EXPIRED', () => {
  const result = getArrivalStatusBadges({
    status: 'expired',
    activatedAt: null,
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.equal(result.arrivedBadge, null);
  assert.deepEqual(result.lifecycleBadge, {
    label: 'EXPIRED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('activated + closed with confirmedArrived false (blank messages) shows only CLOSED', () => {
  const result = getArrivalStatusBadges({
    status: 'closed',
    activatedAt: '2026-12-15T01:00:00Z',
    confirmedArrived: false,
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.equal(result.arrivedBadge, null);
  assert.deepEqual(result.lifecycleBadge, {
    label: 'CLOSED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('activated + expired with confirmedArrived false (blank messages) shows only EXPIRED', () => {
  const result = getArrivalStatusBadges({
    status: 'expired',
    activatedAt: '2026-12-15T01:00:00Z',
    confirmedArrived: false,
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.equal(result.arrivedBadge, null);
  assert.deepEqual(result.lifecycleBadge, {
    label: 'EXPIRED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('activated + active with confirmedArrived false shows ACTIVE instead of ARRIVED', () => {
  const result = getArrivalStatusBadges({
    status: 'active',
    activatedAt: '2026-12-15T01:00:00Z',
    confirmedArrived: false,
    acknowledgedAt: null,
    isDeferred: false,
  });

  assert.equal(result.arrivedBadge, null);
  assert.deepEqual(result.lifecycleBadge, {
    label: 'ACTIVE',
    className: 'bg-sky-100 text-sky-700',
  });
});

test('activated + closed with confirmedArrived true shows ARRIVED and CLOSED', () => {
  const result = getArrivalStatusBadges({
    status: 'closed',
    activatedAt: '2026-12-15T01:00:00Z',
    confirmedArrived: true,
    acknowledgedAt: '2026-12-15T01:01:00Z',
    isDeferred: false,
  });

  assert.deepEqual(result.arrivedBadge, {
    label: 'ARRIVED',
    className: 'bg-emerald-100 text-emerald-700',
  });
  assert.deepEqual(result.lifecycleBadge, {
    label: 'CLOSED',
    className: 'bg-slate-100 text-slate-500',
  });
});

test('ArrivalProviderView renders arrived and lifecycle badge test ids in list and header', async () => {
  const viewSource = await readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8');
  assert.ok(viewSource.includes("import { getArrivalStatusBadges } from './arrivalStatusBadges';"));
  assert.ok(viewSource.includes('data-testid="arrival-item-arrived-badge"'));
  assert.ok(viewSource.includes('data-testid="arrival-item-lifecycle-badge"'));
  assert.ok(viewSource.includes('data-testid="arrival-session-arrived-badge"'));
  assert.ok(viewSource.includes('data-testid="arrival-session-lifecycle-badge"'));
});
