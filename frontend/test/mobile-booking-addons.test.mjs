import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const booking = await readFile(
  new URL('../src/CustomerBookingView.tsx', import.meta.url),
  'utf8',
);
const api = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8');
const schema = await readFile(
  new URL('../../backend/schemas/domain.py', import.meta.url),
  'utf8',
);
const bookingRoute = await readFile(
  new URL('../../backend/routes/booking.py', import.meta.url),
  'utf8',
);

test('phone booking inserts an optional add-ons step without changing the desktop sequence', () => {
  assert.match(booking, /matchMedia\('\(max-width: 639px\)'\)/);
  assert.match(booking, /type Step = 1 \| 'addons' \| 2 \| 3 \| 4/);
  assert.match(booking, /Promise\.all\(\[\s*getServices\(\{ activeOnly: true \}\),\s*getServiceAddons\(\)/);
  assert.match(booking, /isPhoneViewport && offeredAddons\.length > 0 \? 'addons' : 2/);
  assert.match(booking, /showAddonStep \? 'addons' : 1/);
  assert.match(booking, /Skip add-ons →/);
});

test('a service without add-ons keeps the existing service-to-time path', () => {
  assert.match(booking, /offeredAddons\.length > 0 \? 'addons' : 2/);
  assert.match(booking, /setStep\(isPhoneViewport && offeredAddons\.length > 0 \? 'addons' : 2\)/);
});

test('mobile add-on selections survive navigation and enter the booking payload and summary', () => {
  assert.match(booking, /const \[selectedAddonIds, setSelectedAddonIds\] = useState<string\[\]>\(\[\]\)/);
  assert.match(booking, /current\.includes\(addon\.id\)[\s\S]*current\.filter[\s\S]*\.\.\.current, addon\.id/);
  assert.match(booking, /addonIds: isPhoneViewport \? selectedAddonIds : undefined/);
  assert.match(booking, /selectedAddons\.map\(addon =>/);
  assert.match(api, /addonIds\?: string\[\]/);
});

test('server validates and retains selected add-ons in booking data', () => {
  assert.match(schema, /class ManualBookingInput[\s\S]*addonIds: List\[str\]/);
  assert.match(bookingRoute, /One or more selected add-ons are unavailable for this service/);
  assert.match(bookingRoute, /duration = int\(service\.get[\s\S]*for addon in selected_addons/);
  assert.match(bookingRoute, /local_booking\.amount = total_price/);
  assert.match(bookingRoute, /"addons": \[[\s\S]*for addon in selected_addons/);
});
