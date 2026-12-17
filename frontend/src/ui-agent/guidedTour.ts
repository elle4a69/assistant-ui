export interface GuidedTourChapter {
  id: string;
  title: string;
  path: string;
  targetSelectors: string[];
  pointerLabel: string;
  spokenScript: string;
}

export const GUIDED_TOUR_CHAPTERS: readonly GuidedTourChapter[] = [
  {
    id: 'intro_and_bookings',
    title: "Bookings & Rachel's Role",
    path: '/bookings',
    targetSelectors: ['[data-testid="user-nav-bookings-tab"]', 'text:Bookings', 'main'],
    pointerLabel: '1/5 · Bookings',
    spokenScript:
      "Hey Tori, I'm Rachel, your assistant! Whenever you need anything on any screen, all you have to do is say 'Hey Rachel' and I'll jump right in. Quick thing on how we split the work: the Tori SMS agents handle client enquiries and take the bookings. I sit right in the middle overseeing everything once a booking is made — I can tell you when your next booking is, check your tally, move or cancel a booking, message a client, or schedule a task for later. Right here is your Bookings screen — it shows your upcoming clients by first name, time, and price with phone numbers kept private, and statuses stop at Arrived.",
  },
  {
    id: 'availability_and_quiet_hours',
    title: 'Availability & Quiet Hours',
    path: '/bookings?tab=availability',
    targetSelectors: ['text:Availability', '[data-testid="user-nav-bookings-tab"]', 'main'],
    pointerLabel: '2/5 · Availability & Quiet Hours',
    spokenScript:
      "Next is your Availability tab right inside Bookings. This is where you switch your working days and shift hours on or off. Here is how Quiet Hours work: your phone audio alerts automatically turn on 30 minutes before your shift starts, and turn off the moment your shift finishes. Your schedule still updates silently when you're off shift, so you won't get woken up on your time off.",
  },
  {
    id: 'daily_tally_and_arrival_validation',
    title: 'Daily Tally & Arrival Validation',
    path: '/tally',
    targetSelectors: [
      '[data-testid="daily-tally-footer"]',
      '[data-testid="user-nav-tally-tab"]',
      '[data-testid="nav-tally-tab"]',
      'text:Daily Tally',
      '[data-testid="daily-tally-view"]',
    ],
    pointerLabel: '3/5 · Daily Tally',
    spokenScript:
      "Now we're on your Daily Tally page. Every booking that actually turns up shows here with the arrival time, Net, Extras, Gross, and your 40 percent Net share on the right, with your running totals locked at the bottom. One super important rule: a client only turns green Arrived and counts on your Daily Tally once they tap 'I've arrived' AND send at least one message within their check-in window — which is 30 minutes before to 30 minutes after their booking time. Just tapping the button with no message doesn't count as turning up.",
  },
  {
    id: 'arrivals_notifications_and_overlap',
    title: 'Arrivals, Alarms & Overlapping Clients',
    path: '/arrivals',
    targetSelectors: [
      '[data-testid="user-nav-arrivals-tab"]',
      '[data-testid="nav-arrivals-tab"]',
      'text:Arrivals',
      'main',
    ],
    pointerLabel: '4/5 · Arrivals & Alerts',
    spokenScript:
      "Here is your Arrivals screen, where you chat with clients at the door using your 6 quick-reply buttons or anonymized voice call. Quick rundown on your sounds: New Bookings give a short chime, Client Arrivals play the loud siren, End of Booking gives a 5 minute warning alarm, Questions give 2 gentle beeps, and Admin can send an urgent attention alarm. While you're in a booking with a client, In-Booking Mute silences other alerts — except the 5 minute End of Booking warning and Urgent Admin Alarm. And if your next client arrives while you're still with someone, they show as Waiting In Room Deferred, automatically get a polite wait text after about 60 to 90 seconds, and the system stops auto-replying the second you message them yourself.",
  },
  {
    id: 'assistant_bird_in_hand_smart_ripple_questions',
    title: 'Assistant, Bird in the Hand & Questions',
    path: '/assistant',
    targetSelectors: [
      '[data-testid="assistant-tab-questions"]',
      '[data-testid="nav-assistant-tab"]',
      '[data-testid="appointment-assistant-view"]',
      'text:Assistant',
    ],
    pointerLabel: '5/5 · Assistant & Rules',
    spokenScript:
      "Last stop is your Assistant page, where everything we talk about — voice or text — is saved in one place, plus your Questions tab for anything the SMS agents need your answer on. When you answer a Question here, it's saved permanently so the system remembers it next time. And here is how I look after late clients for you: bird in the hand is worth two in the bush — a client who's actually on their way is real money now, while the next one might not even show. So if a client runs 15 or 25 minutes late, I automatically move their booking using buffer time without bothering you. If that physically overlaps the next booking by 15 minutes or more, I text the next client 'What's your ETA?' first, and only ask to nudge them back slightly if they're actually on time. If we haven't heard a word from a client 25 minutes after their start time, I auto-cancel them, and I never nag a client for an ETA more than once every 30 minutes. That's the whole tour Tori — whenever you need me, just say 'Hey Rachel'!",
  },
];

export const GUIDED_TOUR_TRIGGER_RE =
  /\b(guided\s+tour|full\s+tour|onboarding\s+tour|tour\s+(?:of\s+)?(?:my|the)\s+app|walk\s+me\s+through\s+(?:the\s+app|everything))\b/i;

export function isGuidedTourRequest(text: string): boolean {
  return GUIDED_TOUR_TRIGGER_RE.test(text.trim());
}
