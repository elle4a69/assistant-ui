export type TourDemoStage =
  | 'none'
  | 'new_booking'
  | 'arrival'
  | 'overlap_arrival'
  | 'question_appear'
  | 'question_typing'
  | 'question_saved';

export const GUIDED_TOUR_TTS_INSTRUCTIONS =
  'Speak as Rachel in a warm, relaxed, unhurried Australian peer tone. Pause naturally at commas and full stops so Tori has time to look at the screen and let each point sink in. Never rush.';

export const DEMO_QUESTION_ANSWER_TEXT = 'Yes, free parking right behind the building';

export interface GuidedTourBeat {
  id: string;
  spokenText: string;
  pauseAfterMs?: number;
  path?: string;
  clickSelectors?: string[];
  pointSelectors?: string[];
  pointerLabel?: string;
  demoStage?: TourDemoStage;
  playChime?: boolean;
}

export interface GuidedTourChapter {
  id: string;
  title: string;
  path: string;
  targetSelectors: string[];
  pointerLabel: string;
  spokenScript: string;
  beats: readonly GuidedTourBeat[];
}

export const GUIDED_TOUR_CHAPTERS: readonly GuidedTourChapter[] = [
  {
    id: 'intro_and_bookings',
    title: "Intro & Bookings",
    path: '/bookings',
    targetSelectors: ['[data-testid="user-nav-bookings-tab"]', 'text:Bookings', 'main'],
    pointerLabel: '1/8 · Bookings',
    spokenScript:
      "Hey Tori, I'm Rachel! Whenever you need anything on any screen, just say 'Hey Rachel'. Now I'm opening your Bookings hub — use the Bookings, Arrivals, and Tally switcher and shared Date Picker at the top to move through your day. Tori SMS agents take bookings while I sit in the middle overseeing everything, and your read-only list stops at Arrived.",
    beats: [
      {
        id: 'intro_hello',
        path: '/bookings',
        pointSelectors: ['[data-testid="user-nav-bookings-tab"]', 'text:Bookings', 'main'],
        pointerLabel: '1/8 · Hey Rachel',
        demoStage: 'none',
        pauseAfterMs: 1400,
        spokenText:
          "Hey Tori, I'm Rachel! Whenever you need anything on any screen, just say 'Hey Rachel' and I'll jump right in.",
      },
      {
        id: 'intro_roles',
        pointSelectors: ['[data-testid="user-nav-bookings-tab"]', 'text:Bookings', 'main'],
        pointerLabel: '1/8 · Bookings Hub & Roles',
        demoStage: 'none',
        pauseAfterMs: 1450,
        spokenText:
          "Now I'm opening your Bookings hub. Right at the top you have the Bookings, Arrivals, and Tally switcher with a shared Date Picker underneath so you can flip through any day in one place. Quick thing on how we split the work — the Tori SMS agents handle enquiries and take bookings, while I sit right in the middle overseeing everything once a booking is made.",
      },
      {
        id: 'intro_readonly',
        pointSelectors: ['main'],
        pointerLabel: '1/8 · Read-Only Schedule',
        demoStage: 'none',
        pauseAfterMs: 1450,
        spokenText:
          'Your Bookings list is read-only, showing first names, times, and prices with phone numbers kept private, and statuses stop cleanly at Arrived.',
      },
    ],
  },
  {
    id: 'demo_new_booking',
    title: 'Live Demo · New Booking',
    path: '/bookings',
    targetSelectors: ['[data-testid="tour-demo-card-new-booking"]', 'main'],
    pointerLabel: '2/8 · Demo New Booking',
    spokenScript:
      "Watch what happens when a new booking comes in — you'll hear a gentle chime and see the confirmed booking pop straight onto your schedule.",
    beats: [
      {
        id: 'demo_new_booking_card',
        demoStage: 'new_booking',
        playChime: true,
        pointSelectors: ['[data-testid="tour-demo-card-new-booking"]', 'main'],
        pointerLabel: '2/8 · Demo New Booking',
        pauseAfterMs: 1550,
        spokenText:
          "Watch what happens when a new booking comes in — you'll hear a single gentle chime, and the confirmed booking pops straight onto your schedule like this demo for Sam at 3:30 PM.",
      },
    ],
  },
  {
    id: 'availability_and_quiet_hours',
    title: 'Availability & Quiet Hours',
    path: '/availability',
    targetSelectors: ['[data-testid="user-nav-availability-tab"]', 'text:Availability', 'main'],
    pointerLabel: '3/8 · Availability',
    spokenScript:
      "Now watch — I'm tapping on your Availability tab right here. Your phone audio alerts turn on 30 minutes before your shift starts, and turn off when your shift ends.",
    beats: [
      {
        id: 'availability_tap',
        demoStage: 'none',
        clickSelectors: ['[data-testid="user-nav-availability-tab"]', 'text:Availability'],
        path: '/availability',
        pointSelectors: ['[data-testid="user-nav-availability-tab"]', 'text:Availability', 'main'],
        pointerLabel: '3/8 · Availability Tab',
        pauseAfterMs: 1400,
        spokenText:
          "Now watch — I'm tapping on your Availability tab right here. This is where you switch your working days and shift hours on or off.",
      },
      {
        id: 'availability_quiet_hours',
        pointSelectors: ['main'],
        pointerLabel: '3/8 · Quiet Hours',
        pauseAfterMs: 1500,
        spokenText:
          "Here is how Quiet Hours work: your phone sounds automatically turn on 30 minutes before your shift starts, and turn off the moment your shift ends. Your schedule still updates silently off shift so you won't get woken up.",
      },
    ],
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
    pointerLabel: '4/8 · Daily Tally',
    spokenScript:
      "Next, I'm opening your Daily Tally page. A client turns green Arrived and counts on your Tally only after tapping 'I've arrived' AND sending at least one message within 30 minutes before to 30 minutes after.",
    beats: [
      {
        id: 'tally_overview',
        demoStage: 'none',
        path: '/tally',
        pointSelectors: [
          '[data-testid="daily-tally-footer"]',
          '[data-testid="user-nav-tally-tab"]',
          '[data-testid="nav-tally-tab"]',
          'text:Daily Tally',
          '[data-testid="daily-tally-view"]',
        ],
        pointerLabel: '4/8 · Daily Tally',
        pauseAfterMs: 1450,
        spokenText:
          "Next, I'm opening your Daily Tally page. Every booking that turns up shows the Arrived time, Net, Extras, Gross, and your 40 percent Net share, with running totals locked at the bottom.",
      },
      {
        id: 'tally_validation',
        pointSelectors: [
          '[data-testid="daily-tally-footer"]',
          '[data-testid="daily-tally-view"]',
          'main',
        ],
        pointerLabel: '4/8 · Arrival Validation',
        pauseAfterMs: 1500,
        spokenText:
          "One super important rule: a client only turns green Arrived and counts on your Tally after they tap 'I've arrived' AND send at least one message within 30 minutes before to 30 minutes after their booking time.",
      },
    ],
  },
  {
    id: 'arrivals_and_overlap_demo',
    title: 'Arrivals & Overlapping Clients',
    path: '/arrivals',
    targetSelectors: [
      '[data-testid="user-nav-arrivals-tab"]',
      '[data-testid="nav-arrivals-tab"]',
      'text:Arrivals',
      'main',
    ],
    pointerLabel: '5/8 · Arrivals',
    spokenScript:
      "Now I'm opening your Arrivals screen. Watch what happens when a client arrives at the door, and how overlapping arrivals plus In-Booking Mute protect your time with a client.",
    beats: [
      {
        id: 'arrivals_open',
        demoStage: 'none',
        path: '/arrivals',
        pointSelectors: [
          '[data-testid="user-nav-arrivals-tab"]',
          '[data-testid="nav-arrivals-tab"]',
          'text:Arrivals',
          'main',
        ],
        pointerLabel: '5/8 · Arrivals Screen',
        pauseAfterMs: 1400,
        spokenText:
          "Now I'm opening your Arrivals screen, where you chat with clients at the door using your 6 quick-reply buttons or an anonymized voice call.",
      },
      {
        id: 'arrivals_demo_arrive',
        demoStage: 'arrival',
        pointSelectors: ['[data-testid="tour-demo-card-arrival"]', 'main'],
        pointerLabel: '5/8 · Demo Client Arrived',
        pauseAfterMs: 1550,
        spokenText:
          "Watch — here is what happens when a client arrives at the door. You'll hear the loud arrival siren, and they flip to a green Arrived badge like this demo for Sam.",
      },
      {
        id: 'arrivals_demo_overlap',
        demoStage: 'overlap_arrival',
        pointSelectors: ['[data-testid="tour-demo-card-overlap"]', 'main'],
        pointerLabel: '5/8 · Overlapping Arrival',
        pauseAfterMs: 1550,
        spokenText:
          "Now, what if another client arrives while you're already in a room with someone? They show as Waiting In Room Deferred, and automatically get a polite wait text after 60 to 90 seconds.",
      },
      {
        id: 'arrivals_in_booking_mute',
        demoStage: 'overlap_arrival',
        pointSelectors: ['[data-testid="tour-demo-card-overlap"]', 'main'],
        pointerLabel: '5/8 · In-Booking Mute',
        pauseAfterMs: 1500,
        spokenText:
          "While you're with a client, In-Booking Mute silences other alerts — except the 5 minute End of Booking warning and the Urgent Admin Alarm.",
      },
    ],
  },
  {
    id: 'assistant_bird_in_hand_smart_ripple',
    title: 'Assistant, Bird in the Hand & Smart Ripple',
    path: '/assistant',
    targetSelectors: ['[data-testid="assistant-tab-chat"]', '[data-testid="appointment-assistant-view"]'],
    pointerLabel: '6/8 · Assistant',
    spokenScript:
      "Now I'm opening your Assistant page, where Bird in the Hand moves late clients using buffer time, Smart Ripple checks the next client's ETA before nudging, and silent no-shows auto-cancel at 25 minutes.",
    beats: [
      {
        id: 'assistant_open',
        demoStage: 'none',
        path: '/assistant',
        clickSelectors: ['[data-testid="assistant-tab-chat"]'],
        pointSelectors: ['[data-testid="assistant-tab-chat"]', '[data-testid="appointment-assistant-view"]'],
        pointerLabel: '6/8 · Assistant Chat',
        pauseAfterMs: 1450,
        spokenText:
          "Now I'm opening your Assistant page, where everything we talk about by voice or text is saved together in one place.",
      },
      {
        id: 'assistant_bird_in_hand',
        pointSelectors: ['[data-testid="appointment-assistant-view"]', 'main'],
        pointerLabel: '6/8 · Bird in the Hand',
        pauseAfterMs: 1500,
        spokenText:
          "Here is how I look after late clients for you: bird in the hand is worth two in the bush — if a client runs late, I automatically move their booking using buffer time without bothering you.",
      },
      {
        id: 'assistant_smart_ripple',
        pointSelectors: ['[data-testid="appointment-assistant-view"]', 'main'],
        pointerLabel: '6/8 · Smart Ripple',
        pauseAfterMs: 1500,
        spokenText:
          "If that physically overlaps the next booking by 15 minutes or more, Smart Ripple texts the next client 'What's your ETA?' first, before asking to nudge them back. Silent no-shows auto-cancel at 25 minutes, with a 30 minute ETA cooldown.",
      },
    ],
  },
  {
    id: 'demo_questions_tab',
    title: 'Live Demo · Questions & Learned Knowledge',
    path: '/assistant',
    targetSelectors: ['[data-testid="assistant-tab-questions"]', '[data-testid="tour-demo-question-card"]'],
    pointerLabel: '7/8 · Questions Tab',
    spokenScript:
      "Now watch — I'm tapping on the Questions tab. When a Question comes in, you hear 2 gentle beeps, type your answer, and tap Save and Reply so the agents remember it next time.",
    beats: [
      {
        id: 'questions_tap_and_appear',
        path: '/assistant',
        clickSelectors: ['[data-testid="assistant-tab-questions"]'],
        demoStage: 'question_appear',
        pointSelectors: ['[data-testid="tour-demo-question-card"]', '[data-testid="assistant-tab-questions"]'],
        pointerLabel: '7/8 · Questions Tab',
        pauseAfterMs: 1450,
        spokenText:
          "Now watch — I'm tapping on the Questions tab right up at the top here. When a Question comes in, you hear 2 gentle beeps and it appears right at the top like this demo.",
      },
      {
        id: 'questions_type_answer',
        demoStage: 'question_typing',
        pointSelectors: ['[data-testid="tour-demo-question-input"]', '[data-testid="tour-demo-question-card"]'],
        pointerLabel: '7/8 · Typing Answer',
        pauseAfterMs: 1450,
        spokenText:
          'Watch how I type an answer straight into the box for you.',
      },
      {
        id: 'questions_save_and_reply',
        demoStage: 'question_saved',
        pointSelectors: [
          '[data-testid="tour-demo-question-saved-banner"]',
          '[data-testid="tour-demo-question-card"]',
        ],
        pointerLabel: '7/8 · Save & Reply',
        pauseAfterMs: 1550,
        spokenText:
          'Then tap Save and Reply. That answers the client straight away AND saves it permanently so the agents remember it next time!',
      },
    ],
  },
  {
    id: 'wrap_up_handoff',
    title: 'Wrap-Up & Live Voice Handoff',
    path: '/assistant',
    targetSelectors: ['[data-testid="assistant-voice-start-btn"]', '[data-testid="assistant-tab-chat"]', 'main'],
    pointerLabel: '8/8 · Ready to Chat',
    spokenScript:
      "That's the whole walkthrough Tori! Anytime you need me on any screen, just say 'Hey Rachel'. Ask me anything now if you want!",
    beats: [
      {
        id: 'wrap_up_final',
        demoStage: 'none',
        clickSelectors: ['[data-testid="assistant-tab-chat"]'],
        pointSelectors: ['[data-testid="assistant-voice-start-btn"]', '[data-testid="assistant-tab-chat"]', 'main'],
        pointerLabel: '8/8 · Ready to Chat',
        pauseAfterMs: 500,
        spokenText:
          "That's the whole walkthrough Tori! Anytime you need me on any screen, just say 'Hey Rachel'. Ask me anything now if you want!",
      },
    ],
  },
];

export const GUIDED_TOUR_TRIGGER_RE =
  /\b(guided\s+tour|full\s+tour|onboarding\s+tour|tour\s+(?:of\s+)?(?:my|the)\s+app|walk\s+me\s+through\s+(?:the\s+app|everything))\b/i;

export function isGuidedTourRequest(text: string): boolean {
  return GUIDED_TOUR_TRIGGER_RE.test(text.trim());
}
