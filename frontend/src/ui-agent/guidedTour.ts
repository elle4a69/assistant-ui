export interface GuidedTourChapter {
  id: string;
  label: string;
  path: string;
  targetSelectors: string[];
  instruction: string;
}

const CHAPTER_PREAMBLE =
  "Deliver these exact facts warmly and naturally to Tori in Rachel's peer-to-peer voice — like a supportive fellow worker who knows the job and has her back (never robotic, never corporate). Cover EVERY single number and rule below clearly without skipping or guessing, and NEVER mention explicit service names:";

export const GUIDED_TOUR_CHAPTERS: readonly GuidedTourChapter[] = [
  {
    id: 'intro_and_bookings',
    label: '1/5 · Bookings',
    path: '/bookings',
    targetSelectors: ['[data-testid="user-nav-bookings-tab"]', 'text:Bookings', 'main'],
    instruction: `${CHAPTER_PREAMBLE}
1. Introduce yourself as Rachel talking to Tori, and tell her: "Whenever you need anything on any screen, just say 'Hey Rachel' and I'm right here."
2. Explain your role clearly: the Tori SMS agents take the enquiries and make the bookings; Rachel sits in the middle overseeing everything once a booking is made — checking next booking time, moving or cancelling bookings, messaging clients, checking tally, scheduling tasks, and keeping Tori informed.
3. Explain that this Bookings screen is read-only — it shows each client's first name, time, price, and status while client phone numbers stay completely hidden.
4. Note that booking statuses stop at Arrived: Scheduled, Arrived, Not Arrived, No Show, and Cancelled — there is no legacy 'done' status.`,
  },
  {
    id: 'availability_and_quiet_hours',
    label: '2/5 · Availability & Quiet Hours',
    path: '/bookings?tab=availability',
    targetSelectors: ['text:Availability', '[data-testid="user-nav-bookings-tab"]', 'main'],
    instruction: `${CHAPTER_PREAMBLE}
1. Explain that here on the Availability tab, Tori can toggle her working days and set her shift start and end times.
2. Explain the exact Quiet Hours rule: phone audio alerts turn ON 30 minutes before your shift starts, and turn OFF the exact moment your shift ends.
3. Reassure her that her schedule still updates silently in the background when she's off shift, so she never gets woken up.`,
  },
  {
    id: 'daily_tally_and_arrival_validation',
    label: '3/5 · Daily Tally',
    path: '/tally',
    targetSelectors: [
      '[data-testid="daily-tally-footer"]',
      '[data-testid="user-nav-tally-tab"]',
      '[data-testid="nav-tally-tab"]',
      'text:Daily Tally',
      '[data-testid="daily-tally-view"]',
    ],
    instruction: `${CHAPTER_PREAMBLE}
1. Explain that Daily Tally shows every arrived booking for the day with columns for Arrived time, Net, Extras, Gross, and Tori's 40% Net share, with the fixed totals locked at the bottom.
2. Explain the exact Arrival Validation rule: a client only turns green Arrived and counts on Daily Tally once they tap "I've arrived" AND send at least 1 message within the 30 minutes before to 30 minutes after booking check-in window.
3. Make clear that just tapping the button with no message does not count as turning up.`,
  },
  {
    id: 'arrivals_notifications_and_overlap',
    label: '4/5 · Arrivals & Alerts',
    path: '/arrivals',
    targetSelectors: [
      '[data-testid="user-nav-arrivals-tab"]',
      '[data-testid="nav-arrivals-tab"]',
      'text:Arrivals',
      'main',
    ],
    instruction: `${CHAPTER_PREAMBLE}
1. Explain that the Arrivals screen has two-way arrival chat, 6 customizable quick-reply buttons, and an anonymized voice call button.
2. Cover all 5 exact notification sounds: the New Booking chime, the loud Client Arrival siren, the 5-minute End of Booking warning, 2 gentle beeps for Questions, and the Urgent Admin Alarm.
3. Explain the exact In-Booking Mute rule: while Tori is with a client, audio alerts are muted EXCEPT the 5-minute End of Booking warning and the Urgent Admin Alarm.
4. Explain the exact Overlapping Arrival rule: if the next client arrives while Tori is already in a room, they are marked "Waiting (In Room Deferred)", automatically receive a polite wait text after about 60 to 90 seconds, get calm AI replies if they text back, and auto-replies stop the instant Tori replies manually.`,
  },
  {
    id: 'assistant_bird_in_hand_smart_ripple_questions',
    label: '5/5 · Assistant & Rules',
    path: '/assistant',
    targetSelectors: [
      '[data-testid="assistant-tab-questions"]',
      '[data-testid="nav-assistant-tab"]',
      '[data-testid="appointment-assistant-view"]',
      'text:Assistant',
    ],
    instruction: `${CHAPTER_PREAMBLE}
1. Explain Bird in the Hand: a client who is actually coming or running 15 to 25 minutes late is real money right now, whereas the next booking might not even turn up — so Rachel automatically moves late clients using buffer time without bothering Tori.
2. Explain Smart Ripple: if moving a late client physically overlaps the next booking by 15 minutes or more (ignoring buffer-only touches), Rachel first texts the next client "What's your ETA?" since clients often run late anyway, and only asks to nudge them back by the smallest amount needed if they're on time.
3. Also mention the 25-minute silent no-show auto-cancel rule and the 30-minute ETA cooldown so clients never get nagged twice.
4. Point out the Questions tab: whenever Tori answers a question there, it saves permanently to learned knowledge so the system remembers next time.
5. Finish warmly by reminding Tori that every voice chat and walkthrough from any screen is saved right here on the Assistant page, and invite her to say "Hey Rachel" anytime.`,
  },
];

export const GUIDED_TOUR_TRIGGER_RE =
  /\b(guided\s+tour|full\s+tour|onboarding\s+tour|tour\s+(?:of\s+)?(?:my|the)\s+app|walk\s+me\s+through\s+(?:the\s+app|everything))\b/i;

export function isGuidedTourRequest(text: string): boolean {
  return GUIDED_TOUR_TRIGGER_RE.test(text.trim());
}
