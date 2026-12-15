import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const totalsSource = await readFile(
  new URL('../src/bookingTotals.ts', import.meta.url),
  'utf8',
);
const bookingsViewSource = await readFile(
  new URL('../src/BookingsView.tsx', import.meta.url),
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
  getNaturalAddons,
} = await import(`data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`);

const ADDONS = [
  { id: 'addon-1', name: 'Natural Sex', price: 100 },
  { id: 'addon-2', name: 'Filming', price: 150 },
];

test('Frank example: $600 booking with + Natural Sex ($100) yields total 600, net 500, 40% share 200', () => {
  const booking = {
    amount: 600,
    serviceName: '1 hr Porn Star Experience (PSE) + Natural Sex',
    summary: 'Davo - 1 hr Porn Star Experience (PSE) + Natural Sex (Tori)',
    status: 'completed',
    providerName: 'Tori',
  };

  const single = calculateBookingAmounts(booking, ADDONS);
  assert.equal(single.total, 600);
  assert.equal(single.naturalDeduction, 100);
  assert.equal(single.net, 500);
  assert.equal(single.netShare40, 200);
  assert.equal(formatAudAmount(single.total), '$600');
  assert.equal(formatAudAmount(single.net), '$500');
  assert.equal(formatAudAmount(single.netShare40), '$200');

  const totals = calculateCompletedBookingTotals([booking], ADDONS);
  assert.deepEqual(totals.rows, [['Tori', 600]]);
  assert.equal(totals.grandTotal, 600);
  assert.equal(totals.totalNaturalDeduction, 100);
  assert.equal(totals.grandNet, 500);
  assert.equal(totals.grandNetShare40, 200);
});

test('mixed day aggregates completed bookings with and without natural add-ons and excludes scheduled/cancelled', () => {
  const bookings = [
    {
      amount: 600,
      summary: 'Davo - 1 hr Porn Star Experience (PSE) + Natural Sex (Tori)',
      status: 'completed',
      providerName: 'Tori',
    },
    {
      amount: 350,
      serviceName: '30 min Girlfriend Experience (GFE)',
      summary: 'Sam - 30 min Girlfriend Experience (GFE) (Tori)',
      status: 'completed',
      providerName: 'Tori',
    },
    {
      amount: 450,
      serviceName: '45 min PSE + Natural Sex',
      summary: 'Alex - 45 min PSE + Natural Sex (Mia)',
      status: 'completed',
      providerName: 'Mia',
    },
    {
      amount: 500,
      summary: 'Scheduled Client - 1 hr PSE + Natural Sex (Tori)',
      status: 'scheduled',
      providerName: 'Tori',
    },
    {
      amount: 400,
      summary: 'Cancelled Client - 1 hr GFE (Tori)',
      status: 'cancelled',
      providerName: 'Tori',
    },
  ];

  const totals = calculateCompletedBookingTotals(bookings, ADDONS);
  assert.deepEqual(totals.rows, [
    ['Mia', 450],
    ['Tori', 950],
  ]);
  assert.equal(totals.grandTotal, 1400);
  assert.equal(totals.totalNaturalDeduction, 200);
  assert.equal(totals.grandNet, 1200);
  assert.equal(totals.grandNetShare40, 480);
});

test('non-integer 40% share formatting handles whole dollars and 2-decimal cents cleanly', () => {
  const a = calculateBookingAmounts({ amount: 250, summary: 'Client - 30 min GFE', status: 'completed' }, ADDONS);
  assert.equal(a.netShare40, 100);
  assert.equal(formatAudAmount(a.netShare40), '$100');

  const b = calculateBookingAmounts({ amount: 125, summary: 'Client - 15 min GFE', status: 'completed' }, ADDONS);
  assert.equal(b.netShare40, 50);
  assert.equal(formatAudAmount(b.netShare40), '$50');

  const c = calculateBookingAmounts({ amount: 101, summary: 'Client - Custom', status: 'completed' }, ADDONS);
  assert.equal(c.netShare40, 40.4);
  assert.equal(formatAudAmount(c.netShare40), '$40.40');
});

test('natural add-on discovery is dynamic and does not invent a fallback deduction when add-ons list is empty', () => {
  assert.equal(getNaturalAddons(ADDONS).length, 1);
  assert.equal(getNaturalAddons([]).length, 0);

  const withoutAddons = calculateBookingAmounts(
    {
      amount: 600,
      summary: 'Davo - 1 hr PSE + Natural Sex (Tori)',
      status: 'completed',
    },
    [],
  );
  assert.equal(withoutAddons.naturalDeduction, 0);
  assert.equal(withoutAddons.net, 600);
  assert.equal(withoutAddons.netShare40, 240);
});

test('BookingsView wires admin-only Total, Net, 40% of Net testids and add-ons warning', () => {
  assert.match(bookingsViewSource, /data-testid="bookings-totals-total"/);
  assert.match(bookingsViewSource, /data-testid="bookings-totals-net"/);
  assert.match(bookingsViewSource, /data-testid="bookings-totals-net-40"/);
  assert.match(bookingsViewSource, /data-testid="bookings-totals-addons-warning"/);
  assert.match(bookingsViewSource, /getServiceAddons\(\)/);
});
