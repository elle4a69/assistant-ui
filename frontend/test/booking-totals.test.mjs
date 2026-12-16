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
  isBookingQualifiedForTotals,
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

test('arrived scheduled bookings qualify for totals while unarrived, cancelled, and no_show do not', () => {
  const scheduledArrived = {
    amount: 600,
    summary: 'Davo - 1 hr PSE + Natural Sex (Tori)',
    status: 'scheduled',
    providerName: 'Tori',
    arrived: true,
  };
  const scheduledNotArrived = {
    amount: 500,
    summary: 'Waiting - 1 hr GFE (Tori)',
    status: 'scheduled',
    providerName: 'Tori',
    arrived: false,
  };
  const scheduledOmittedArrived = {
    amount: 450,
    summary: 'Omitted - 45 min GFE (Tori)',
    status: 'scheduled',
    providerName: 'Tori',
  };
  const completedNotArrived = {
    amount: 350,
    summary: 'Manual Done - 30 min GFE (Mia)',
    status: 'completed',
    providerName: 'Mia',
    arrived: false,
  };
  const cancelledArrived = {
    amount: 400,
    summary: 'Cancelled - 1 hr GFE (Tori)',
    status: 'cancelled',
    providerName: 'Tori',
    arrived: true,
  };
  const noShowArrived = {
    amount: 300,
    summary: 'No Show - 30 min GFE (Tori)',
    status: 'no_show',
    providerName: 'Tori',
    arrived: true,
  };

  assert.equal(isBookingQualifiedForTotals(scheduledArrived), true);
  assert.equal(isBookingQualifiedForTotals(scheduledNotArrived), false);
  assert.equal(isBookingQualifiedForTotals(scheduledOmittedArrived), false);
  assert.equal(isBookingQualifiedForTotals(completedNotArrived), true);
  assert.equal(isBookingQualifiedForTotals(cancelledArrived), false);
  assert.equal(isBookingQualifiedForTotals(noShowArrived), false);

  const totals = calculateCompletedBookingTotals(
    [
      scheduledArrived,
      scheduledNotArrived,
      scheduledOmittedArrived,
      completedNotArrived,
      cancelledArrived,
      noShowArrived,
    ],
    ADDONS,
  );
  assert.deepEqual(totals.rows, [
    ['Mia', 350],
    ['Tori', 600],
  ]);
  assert.equal(totals.grandTotal, 950);
  assert.equal(totals.totalNaturalDeduction, 100);
  assert.equal(totals.grandNet, 850);
  assert.equal(totals.grandNetShare40, 340);
});

test('explicit status arrived qualifies and status not_arrived is excluded even if arrived flag is true', () => {
  const explicitArrived = {
    amount: 550,
    summary: 'Chris - 1 hr GFE (Tori)',
    status: 'arrived',
    providerName: 'Tori',
    arrived: false,
  };
  const explicitNotArrived = {
    amount: 600,
    summary: 'Matt - 1 hr PSE + Natural Sex (Tori)',
    status: 'not_arrived',
    providerName: 'Tori',
    arrived: true,
  };

  assert.equal(isBookingQualifiedForTotals(explicitArrived), true);
  assert.equal(isBookingQualifiedForTotals(explicitNotArrived), false);

  const totals = calculateCompletedBookingTotals([explicitArrived, explicitNotArrived], ADDONS);
  assert.deepEqual(totals.rows, [['Tori', 550]]);
  assert.equal(totals.grandTotal, 550);
  assert.equal(totals.totalNaturalDeduction, 0);
  assert.equal(totals.grandNet, 550);
  assert.equal(totals.grandNetShare40, 220);
});

test('BookingsView wires admin-only Total, Net, 40% of Net testids, edit amount input, status selectors, and add-ons warning', () => {
  assert.match(bookingsViewSource, /data-testid="bookings-totals-total"/);
  assert.match(bookingsViewSource, /data-testid="bookings-totals-net"/);
  assert.match(bookingsViewSource, /data-testid="bookings-totals-net-40"/);
  assert.match(bookingsViewSource, /data-testid="bookings-totals-addons-warning"/);
  assert.match(bookingsViewSource, /data-testid="edit-booking-amount-input"/);
  assert.match(bookingsViewSource, /data-testid=\{`booking-status-select-\$\{booking\.id\}`\}/);
  assert.match(bookingsViewSource, /aria-label="Booking status"/);
  assert.match(bookingsViewSource, /data-testid="edit-booking-status-select"/);
  assert.match(bookingsViewSource, /value:\s*'not_arrived'/);
  assert.match(bookingsViewSource, /value:\s*'arrived'/);
  assert.match(bookingsViewSource, /Arrived &amp; completed bookings/);
  assert.match(bookingsViewSource, /getServiceAddons\(\)/);
});
