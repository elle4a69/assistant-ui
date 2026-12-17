import { useEffect } from 'react'
import {
  BellRing,
  Clock,
  Compass,
  HelpCircle,
  Info,
  LayoutGrid,
  VolumeX,
  X,
} from 'lucide-react'
import { useVoice } from './ui-agent'

interface UserGuideModalProps {
  onClose: () => void
}

export default function UserGuideModal({ onClose }: UserGuideModalProps) {
  const voice = useVoice()

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [onClose])

  return (
    <div
      data-testid="user-guide-modal"
      className="fixed inset-0 z-[80] flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="user-guide-modal-title"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88dvh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white text-slate-900 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-slate-50 px-5 py-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-100 text-indigo-600">
              <HelpCircle className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h2 id="user-guide-modal-title" className="text-base font-black tracking-tight text-slate-900">
                App Guide
              </h2>
              <p className="text-xs font-medium text-slate-500">
                Screens, alerts &amp; how everything works in plain English
              </p>
            </div>
          </div>
          <button
            type="button"
            data-testid="user-guide-close-button"
            onClick={onClose}
            aria-label="Close App Guide"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-200/80 hover:text-slate-700 cursor-pointer"
          >
            <X className="h-4.5 w-4.5" />
          </button>
        </header>

        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4 text-[13px] leading-relaxed text-slate-700">
          {/* Interactive Guided Voice Tour with Rachel */}
          <section className="rounded-xl border border-indigo-300 bg-gradient-to-r from-indigo-50 to-cyan-50 p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="space-y-1 min-w-0">
              <div className="flex items-center gap-2">
                <Compass className="h-4 w-4 shrink-0 text-indigo-600" />
                <h3 className="text-sm font-black text-indigo-950">
                  Prefer a Live Spoken Walkthrough?
                </h3>
              </div>
              <p className="text-xs text-indigo-900/80">
                Let <strong className="text-indigo-950">Rachel</strong> walk you through every screen, notification rule,
                overlapping arrival, and Bird-in-the-Hand live with voice. You can also say{' '}
                <strong className="text-indigo-950">&ldquo;Hey Rachel&rdquo;</strong> anytime on any screen.
              </p>
            </div>
            <button
              type="button"
              data-testid="user-guide-start-tour-button"
              onClick={() => {
                onClose()
                void voice.startGuidedTour()
              }}
              className="shrink-0 inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-extrabold text-white shadow-sm hover:bg-indigo-500 cursor-pointer transition-colors"
            >
              <Compass className="h-4 w-4" />
              Start Full Guided Voice Tour with Rachel
            </button>
          </section>

          {/* 1. Your 3 Main Screens */}
          <section className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <LayoutGrid className="h-4 w-4 shrink-0 text-indigo-600" />
              <h3 className="text-sm font-black text-slate-900">1. Your 3 Main Screens</h3>
            </div>
            <ul className="space-y-2 pl-1">
              <li>
                <strong className="text-slate-900">Bookings Hub (Bookings | Arrivals | Tally):</strong> Use the pill
                switcher and shared Date Picker at the top to switch between:
                <ul className="mt-1 list-disc space-y-1 pl-5">
                  <li>
                    <strong className="text-slate-900">Bookings:</strong> Your daily schedule (switch between{' '}
                    <strong className="text-slate-900">Day View</strong> and{' '}
                    <strong className="text-slate-900">List View</strong>). Shows each client&apos;s first name,
                    service, time, price, and status (<strong className="text-slate-900">Scheduled</strong>,{' '}
                    <strong className="text-slate-900">Arrived</strong>,{' '}
                    <strong className="text-slate-900">Not Arrived</strong>,{' '}
                    <strong className="text-slate-900">No Show</strong>, or{' '}
                    <strong className="text-slate-900">Cancelled</strong>).
                  </li>
                  <li>
                    <strong className="text-slate-900">Arrivals:</strong> Your live chat with clients who have
                    arrived. Tap any arrived client to type a message or tap one of your quick reply buttons (
                    <code className="rounded bg-slate-200/80 px-1 py-0.5 text-[11px] font-bold text-slate-800">5min</code>,{' '}
                    <code className="rounded bg-slate-200/80 px-1 py-0.5 text-[11px] font-bold text-slate-800">10min</code>,{' '}
                    <code className="rounded bg-slate-200/80 px-1 py-0.5 text-[11px] font-bold text-slate-800">15min</code>,{' '}
                    <code className="rounded bg-slate-200/80 px-1 py-0.5 text-[11px] font-bold text-slate-800">I&apos;m Ready</code>,{' '}
                    <code className="rounded bg-slate-200/80 px-1 py-0.5 text-[11px] font-bold text-slate-800">Anon</code>).
                    Clients who actually turned up and sent a message keep a green{' '}
                    <strong className="text-emerald-700">ARRIVED</strong> badge.
                  </li>
                  <li>
                    <strong className="text-slate-900">Tally:</strong> See everyone who actually turned up that day,
                    with their <strong className="text-slate-900">Arrived</strong> time,{' '}
                    <strong className="text-slate-900">Net</strong>, <strong className="text-slate-900">Extras</strong>,{' '}
                    <strong className="text-slate-900">Gross</strong>, and{' '}
                    <strong className="text-slate-900">40% Net</strong>, plus the day&apos;s totals fixed at the bottom.
                  </li>
                </ul>
              </li>
              <li>
                <strong className="text-slate-900">Availability:</strong> Your dedicated tab to turn your working days
                and shift hours on or off and control when Quiet Hours mute notifications.
              </li>
              <li>
                <strong className="text-slate-900">Assistant:</strong> Chat with Rachel, launch the Guided Tour or
                Diagnostics, and answer client <strong className="text-slate-900">Questions</strong> or follow up alerts
                if a client is running late or needs to reschedule.
              </li>
            </ul>
          </section>

          {/* 2. Notifications & Sounds */}
          <section className="rounded-xl border border-amber-200/80 bg-amber-50/40 p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <BellRing className="h-4 w-4 shrink-0 text-amber-600" />
              <h3 className="text-sm font-black text-slate-900">2. Notifications &amp; Sounds (What Each One Means)</h3>
            </div>
            <ul className="space-y-2 pl-1">
              <li>
                <strong className="text-slate-900">New Booking or Rescheduled Booking:</strong> A short chime lets you
                know a new booking was confirmed or an existing client moved their booking time.
              </li>
              <li>
                <strong className="text-slate-900">Client Has Arrived:</strong> A loud continuous alarm and popup when
                your client checks in outside. Tap <strong className="text-slate-900">Open conversation</strong> to
                silence the alarm and go straight into their chat so you can message them or send room details.
              </li>
              <li>
                <strong className="text-slate-900">No Reply Reminder:</strong> If you clear an arrival alert without
                sending the client a message, a follow up alarm will remind you so they are not left waiting outside.
              </li>
              <li>
                <strong className="text-slate-900">Arrival Chat Message:</strong> A short alert chime when an arrived
                client sends you a message in the arrival chat.
              </li>
              <li>
                <strong className="text-slate-900">Booking Ending Alarm:</strong> Sounds when your current booking is
                wrapping up.
              </li>
              <li>
                <strong className="text-rose-700">Urgent Admin Attention Alarm:</strong> A loud air raid siren layered
                with a high pitched squeal triggered manually by Frank when he needs your attention immediately. His
                message explaining what it is about appears right on your screen, and the alarm continues until
                silenced.
              </li>
            </ul>
          </section>

          {/* 3. When Your Phone Stays Quiet Automatically */}
          <section className="rounded-xl border border-teal-200/80 bg-teal-50/40 p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <VolumeX className="h-4 w-4 shrink-0 text-teal-600" />
              <h3 className="text-sm font-black text-slate-900">3. When Your Phone Stays Quiet Automatically</h3>
            </div>
            <ul className="space-y-2 pl-1">
              <li>
                <strong className="text-slate-900">Outside Scheduled Work Hours:</strong> Audio alerts are muted when you
                are scheduled off work. Audio alerts automatically turn{' '}
                <strong className="text-slate-900">ON 30 minutes before your shift starts</strong> and turn{' '}
                <strong className="text-slate-900">OFF when your shift ends</strong>. Your Bookings schedule still
                updates silently in the background.
              </li>
              <li>
                <strong className="text-slate-900">While You Are With a Client:</strong> Audio alerts are muted while you
                are in an active booking so you are not interrupted. The only alerts that still come through are:
                <ol className="mt-1.5 list-decimal space-y-1 pl-5">
                  <li>
                    The <strong className="text-slate-900">Booking Ending</strong> alarm.
                  </li>
                  <li>
                    Frank&apos;s <strong className="text-slate-900">Urgent Admin Attention</strong> alarm.
                  </li>
                </ol>
              </li>
            </ul>
          </section>

          {/* 4. What Happens If Another Client Arrives While You Are With a Client */}
          <section className="rounded-xl border border-indigo-200/80 bg-indigo-50/40 p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <Clock className="h-4 w-4 shrink-0 text-indigo-600" />
              <h3 className="text-sm font-black text-slate-900">
                4. What Happens If Another Client Arrives While You Are With a Client
              </h3>
            </div>
            <ol className="list-decimal space-y-2.5 pl-5">
              <li>
                <strong className="text-slate-900">Your phone stays quiet:</strong> The system detects you are currently
                in a booking and marks the new arrival as{' '}
                <strong className="text-slate-900">Waiting (In Room Deferred)</strong> instead of setting off the loud
                siren. With in booking mute enabled, your phone stays silent.
              </li>
              <li>
                <strong className="text-slate-900">The waiting client is looked after automatically:</strong>
                <ul className="mt-1 list-disc space-y-1 pl-5">
                  <li>
                    About <strong className="text-slate-900">60 to 90 seconds</strong> after they check in, the system
                    automatically sends them a polite message letting them know roughly how many minutes until you are
                    ready.
                  </li>
                  <li>
                    If they reply while waiting outside, the AI answers naturally (after a short 30 to 45 second pause)
                    to keep them calm and informed.
                  </li>
                </ul>
              </li>
              <li>
                <strong className="text-slate-900">As soon as your current booking finishes:</strong>
                <ul className="mt-1 list-disc space-y-1 pl-5">
                  <li>
                    Your <strong className="text-slate-900">Booking Ending</strong> alarm still sounds as normal.
                  </li>
                  <li>
                    Once your current booking ends, the full loud <strong className="text-slate-900">Client Arrived</strong>{' '}
                    alarm fires for the waiting client so you can send them room details right away.
                  </li>
                  <li>
                    If you finish early and open <strong className="text-slate-900">Arrivals</strong> yourself, the
                    waiting client is already visible in your list; the moment you send them a message or quick reply,
                    the automatic wait replies stop immediately.
                  </li>
                </ul>
              </li>
            </ol>
          </section>

          {/* 5. Good to Know */}
          <section className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <Info className="h-4 w-4 shrink-0 text-slate-600" />
              <h3 className="text-sm font-black text-slate-900">5. Good to Know</h3>
            </div>
            <ul className="space-y-2 pl-1">
              <li>
                <strong className="text-slate-900">Client Check In Window:</strong> Clients can only check in within{' '}
                <strong className="text-slate-900">30 minutes before or after</strong> their booking time. If they tap
                the check in button too early, a popup tells them their booking time and the earliest time they can
                check in.
              </li>
              <li>
                <strong className="text-slate-900">Rescheduling &amp; Cancelling:</strong> Clients have{' '}
                <strong className="text-slate-900">Reschedule</strong> and{' '}
                <strong className="text-slate-900">Cancel</strong> buttons right under their check in button (both with
                confirmation popups so they do not tap them by accident).
              </li>
              <li>
                <strong className="text-slate-900">What Counts as Arrived:</strong> A client only counts as{' '}
                <strong className="text-slate-900">Arrived</strong> (and only shows up on{' '}
                <strong className="text-slate-900">Daily Tally</strong>) once they tap check in{' '}
                <strong className="text-slate-900">and</strong> send at least one message.
              </li>
              <li>
                <strong className="text-slate-900">Stay Logged In:</strong> Keep the app logged in on your phone so live
                alerts and notifications arrive reliably.
              </li>
            </ul>
          </section>
        </div>

        <footer className="flex shrink-0 items-center justify-end border-t border-slate-200 bg-slate-50 px-5 py-3.5">
          <button
            type="button"
            data-testid="user-guide-got-it-button"
            onClick={onClose}
            className="rounded-xl bg-indigo-600 px-5 py-2 text-xs font-bold text-white shadow-sm hover:bg-indigo-500 cursor-pointer"
          >
            Got It
          </button>
        </footer>
      </div>
    </div>
  )
}
