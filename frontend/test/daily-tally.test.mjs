import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const totalsSource = await readFile(
  new URL('../src/bookingTotals.ts', import.meta.url),
  'utf8',
);
const dailyTallySource = await readFile(
  new URL('../src/DailyTallyView.tsx', import.meta.url),
  'utf8',
);
const appSource = await readFile(
  new URL('../src/App.tsx', import.meta.url),
  'utf8',
);

const transpiled = ts.transpileModule(totalsSource, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2020,
  },
}).outputText;

const {
  calculateBookingAmounts,
  calculateCompletedBookingTotals,
  formatAudAmount,
  isBookingQualifiedForTotals,
} = await import(`data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`);

const ADDONS = [
  { id: 'addon-1', name: 'Natural Sex', price: 100 },
  { id: 'addon-2', name: 'Filming', price: 150 },
];

test('DailyTallyView keeps totals footer fixed at bottom while scrolling arrivals list', () => {
  assert.match(dailyTallySource, /flex h-full min-h-0 flex-col overflow-hidden/);
  assert.match(dailyTallySource, /data-testid="daily-tally-list"[\s\S]*?flex-1 min-h-0 overflow-y-auto/);
  assert.match(dailyTallySource, /<footer[\s\S]*?data-testid="daily-tally-footer"[\s\S]*?shrink-0/);
});

test('DailyTallyView renders Arrived, Net, Extras, Gross, 40% Net columns and all 4 footer data-testids', () => {
  assert.match(dailyTallySource, />Arrived</);
  assert.match(dailyTallySource, />Net</);
  assert.match(dailyTallySource, />Extras</);
  assert.match(dailyTallySource, />Gross</);
  assert.match(dailyTallySource, />40% Net</);

  // Arrived column displays formatted booking.arrivedAt time and Done tag is removed
  assert.match(dailyTallySource, /data-testid=\{`daily-tally-row-arrived-\$\{booking\.id\}`\}/);
  assert.match(dailyTallySource, /booking\.arrivedAt \? formatBusinessTime\(booking\.arrivedAt\) : ''/);
  assert.doesNotMatch(dailyTallySource, />\s*Done\s*</);

  assert.match(dailyTallySource, /data-testid="daily-tally-total-net"/);
  assert.match(dailyTallySource, /data-testid="daily-tally-total-extras"/);
  assert.match(dailyTallySource, /data-testid="daily-tally-total-gross"/);
  assert.match(dailyTallySource, /data-testid="daily-tally-total-net-40"/);

  // Reuses bookingTotals.ts helpers rather than duplicating math
  assert.match(dailyTallySource, /from '\.\/bookingTotals'/);
  assert.match(dailyTallySource, /isBookingQualifiedForTotals/);
  assert.match(dailyTallySource, /calculateBookingAmounts/);
  assert.match(dailyTallySource, /calculateCompletedBookingTotals/);
  assert.match(dailyTallySource, /formatAudAmount/);
});

test('App.tsx wires /tally for both Admin and User roles', () => {
  assert.match(appSource, /import DailyTallyView from '\.\/DailyTallyView'/);
  assert.match(appSource, /\|\s*'tally'/);
  assert.match(appSource, /if \(path === '\/tally'\) return 'tally';/);
  assert.match(appSource, /\{view === 'tally' && \(/);
  assert.match(appSource, /<DailyTallyView/);
  assert.match(appSource, /navigateTo\('tally', '\/tally'\)/);
  assert.match(appSource, /data-testid="nav-tally-tab"/);
  assert.match(appSource, /data-testid="user-nav-tally-tab"/);
  assert.match(appSource, /data-testid="user-bookings-hub"/);

  // Verify user route guard allows /tally and /availability
  const userGuardMatch = appSource.match(/if \(isUser\) \{([\s\S]*?)\}/);
  assert.ok(userGuardMatch, 'Expected isUser route branch in resolveViewFromLocation');
  assert.match(userGuardMatch[1], /if \(path === '\/tally'\) return 'tally';/);
  assert.match(userGuardMatch[1], /if \(path === '\/availability'\) return 'availability';/);

  // Verify user redirect & popstate guards keep /tally and /availability allowed
  assert.match(appSource, /path !== '\/bookings' && path !== '\/availability' && path !== '\/tally'/);

  // Verify dedicated Availability tab is wired on desktop & mobile nav and legacy helper is retired
  assert.match(appSource, /data-testid="user-nav-availability-tab"/);
  assert.match(appSource, /id:\s*'user-availability'/);
  assert.doesNotMatch(appSource, /openUserBookingsTab\('availability'\)/);
});

test('multi-booking arrived day tally computes Net $750, Extras $100, Gross $850, 40% Net $300', () => {
  const bookings = [
    {
      amount: 600,
      serviceName: '1 hr PSE + Natural Sex',
      summary: 'Davo - 1 hr PSE + Natural Sex (Tori)',
      status: 'scheduled',
      arrived: true,
      providerName: 'Tori',
    },
    {
      amount: 250,
      serviceName: '30 min GFE',
      summary: 'Sam - 30 min GFE (Tori)',
      status: 'completed',
      arrived: true,
      providerName: 'Tori',
    },
    {
      amount: 400,
      serviceName: '45 min GFE',
      summary: 'Not Arrived - 45 min GFE (Tori)',
      status: 'scheduled',
      arrived: false,
      providerName: 'Tori',
    },
    {
      amount: 300,
      serviceName: '30 min GFE',
      summary: 'Cancelled - 30 min GFE (Tori)',
      status: 'cancelled',
      arrived: true,
      providerName: 'Tori',
    },
  ];

  const qualified = bookings.filter(isBookingQualifiedForTotals);
  assert.equal(qualified.length, 2);

  const first = calculateBookingAmounts(qualified[0], ADDONS);
  assert.equal(first.net, 500);
  assert.equal(first.naturalDeduction, 100);
  assert.equal(first.total, 600);
  assert.equal(first.netShare40, 200);

  const second = calculateBookingAmounts(qualified[1], ADDONS);
  assert.equal(second.net, 250);
  assert.equal(second.naturalDeduction, 0);
  assert.equal(second.total, 250);
  assert.equal(second.netShare40, 100);

  const totals = calculateCompletedBookingTotals(bookings, ADDONS);
  assert.equal(totals.grandNet, 750);
  assert.equal(totals.totalNaturalDeduction, 100);
  assert.equal(totals.grandTotal, 850);
  assert.equal(totals.grandNetShare40, 300);

  assert.equal(formatAudAmount(totals.grandNet), '$750');
  assert.equal(formatAudAmount(totals.totalNaturalDeduction), '$100');
  assert.equal(formatAudAmount(totals.grandTotal), '$850');
  assert.equal(formatAudAmount(totals.grandNetShare40), '$300');
});
