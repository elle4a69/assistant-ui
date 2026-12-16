import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const modalSource = await readFile(
  new URL('../src/UserGuideModal.tsx', import.meta.url),
  'utf8',
);
const appSource = await readFile(
  new URL('../src/App.tsx', import.meta.url),
  'utf8',
);

test('UserGuideModal renders mobile-friendly overlay, fixed header/footer, scrollable body, and Escape/backdrop close', () => {
  assert.match(modalSource, /data-testid="user-guide-modal"/);
  assert.match(modalSource, /fixed inset-0 z-\[80\]/);
  assert.match(modalSource, /data-testid="user-guide-close-button"/);
  assert.match(modalSource, /App Guide/);
  assert.match(modalSource, /flex-1 min-h-0 overflow-y-auto/);
  assert.match(modalSource, /<header[^>]*shrink-0/);
  assert.match(modalSource, /<footer[^>]*shrink-0/);
  assert.match(modalSource, /Got It/);
  assert.match(modalSource, /event\.key === 'Escape'/);
  assert.match(modalSource, /onClick=\{onClose\}/);
  assert.match(modalSource, /event\.stopPropagation\(\)/);
});

test('UserGuideModal includes all 5 plain-English sections and key details', () => {
  // 1. Your 4 Main Screens
  assert.match(modalSource, /1\. Your 4 Main Screens/);
  assert.match(modalSource, /Bookings:/);
  assert.match(modalSource, /Availability/);
  assert.match(modalSource, /Daily Tally:/);
  assert.match(modalSource, /Arrivals:/);
  assert.match(modalSource, /Assistant:/);

  // 2. Notifications & Sounds
  assert.match(modalSource, /2\. Notifications &amp; Sounds/);
  assert.match(modalSource, /New Booking or Rescheduled Booking:/);
  assert.match(modalSource, /Client Has Arrived:/);
  assert.match(modalSource, /Open conversation/);
  assert.match(modalSource, /No Reply Reminder:/);
  assert.match(modalSource, /Arrival Chat Message:/);
  assert.match(modalSource, /Booking Ending Alarm:/);
  assert.match(modalSource, /Urgent Admin Attention Alarm:/);

  // 3. When Your Phone Stays Quiet Automatically
  assert.match(modalSource, /3\. When Your Phone Stays Quiet Automatically/);
  assert.match(modalSource, /Outside Scheduled Work Hours:/);
  assert.match(modalSource, /ON 30 minutes before your shift starts/);
  assert.match(modalSource, /OFF when your shift ends/);
  assert.match(modalSource, /While You Are With a Client:/);

  // 4. What Happens If Another Client Arrives While You Are With a Client
  assert.match(modalSource, /4\. What Happens If Another Client Arrives While You Are With a Client/);
  assert.match(modalSource, /Waiting \(In Room Deferred\)/);
  assert.match(modalSource, /60 to 90 seconds/);
  assert.match(modalSource, /automatic wait replies stop immediately/);

  // 5. Good to Know
  assert.match(modalSource, /5\. Good to Know/);
  assert.match(modalSource, /30 minutes before or after/);
  assert.match(modalSource, /Rescheduling &amp; Cancelling:/);
  assert.match(modalSource, /What Counts as Arrived:/);
  assert.match(modalSource, /Stay Logged In:/);
});

test('App.tsx wires desktop user-guide-button, mobile user-guide nav tab, and UserGuideModal for isUser', () => {
  assert.match(appSource, /import UserGuideModal from '\.\/UserGuideModal'/);
  assert.match(appSource, /\bHelpCircle\b/);
  assert.match(appSource, /const \[userGuideOpen, setUserGuideOpen\] = useState\(false\);/);
  assert.match(appSource, /data-testid="user-guide-button"/);
  assert.match(appSource, /id:\s*'user-guide'/);
  assert.match(appSource, /label:\s*'Guide'/);
  assert.match(appSource, /\{isUser && userGuideOpen && !isStandalone && \(\s*<UserGuideModal onClose=\{\(\) => setUserGuideOpen\(false\)\} \/>\s*\)\}/);
});
