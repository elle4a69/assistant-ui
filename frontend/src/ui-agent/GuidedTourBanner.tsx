import {
  BellRing,
  CalendarCheck2,
  CheckCircle2,
  Clock,
  Loader2,
  Pause,
  Play,
  SkipBack,
  SkipForward,
  Sparkles,
  Square,
  VolumeX,
} from 'lucide-react';
import { useVoice } from './VoiceProvider';

export function GuidedTourBanner() {
  const {
    tourState,
    tourDemoStage,
    startGuidedTour,
    pauseGuidedTour,
    resumeGuidedTour,
    nextGuidedTourChapter,
    stopGuidedTour,
  } = useVoice();

  if (!tourState.active) {
    return null;
  }

  const isLastChapter = tourState.chapterIndex >= tourState.totalChapters - 1;
  const showOverlayDemoCard =
    tourDemoStage === 'new_booking' ||
    tourDemoStage === 'arrival' ||
    tourDemoStage === 'overlap_arrival';

  return (
    <>
      <div
        data-agent-ignore="true"
        data-testid="guided-tour-banner"
        role="region"
        aria-label="Rachel's Guided Tour controls"
        className="fixed top-3 left-1/2 z-[82] w-[min(94vw,560px)] -translate-x-1/2 rounded-2xl border border-indigo-400/40 bg-slate-950/95 px-4 py-3 text-slate-100 shadow-2xl backdrop-blur-xl"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 text-[11px] font-extrabold tracking-wide text-cyan-300">
              {tourState.loading ? (
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-amber-300" />
              ) : (
                <Sparkles className="h-3.5 w-3.5 shrink-0 text-amber-300" />
              )}
              <span className="truncate" data-testid="guided-tour-banner-title">
                Rachel&apos;s Guided Tour • Step {tourState.chapterIndex + 1} of{' '}
                {tourState.totalChapters}: {tourState.title}
              </span>
            </div>
            <p
              data-testid="guided-tour-banner-subtitle"
              className="mt-1 line-clamp-3 text-xs leading-relaxed text-slate-200/95"
            >
              {tourState.subtitle}
            </p>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              data-testid="guided-tour-restart-btn"
              onClick={() => void startGuidedTour()}
              title="Restart tour from Step 1"
              className="inline-flex items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-500/20 px-2 py-1.5 text-[11px] font-bold text-amber-200 hover:bg-amber-500/30 cursor-pointer transition-colors"
            >
              <SkipBack className="h-3 w-3" />
              <span className="hidden sm:inline">Restart</span>
            </button>

            {tourState.paused ? (
              <button
                type="button"
                data-testid="guided-tour-resume-btn"
                onClick={resumeGuidedTour}
                disabled={tourState.loading}
                title="Resume tour"
                className="inline-flex items-center gap-1 rounded-lg border border-emerald-400/40 bg-emerald-500/20 px-2.5 py-1.5 text-[11px] font-bold text-emerald-200 hover:bg-emerald-500/30 disabled:opacity-45 cursor-pointer transition-colors"
              >
                <Play className="h-3 w-3" />
                Resume
              </button>
            ) : (
              <button
                type="button"
                data-testid="guided-tour-pause-btn"
                onClick={pauseGuidedTour}
                disabled={tourState.loading}
                title="Pause tour"
                className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-white/10 px-2.5 py-1.5 text-[11px] font-bold text-slate-100 hover:bg-white/20 disabled:opacity-45 cursor-pointer transition-colors"
              >
                <Pause className="h-3 w-3" />
                Pause
              </button>
            )}

            <button
              type="button"
              data-testid="guided-tour-next-btn"
              onClick={nextGuidedTourChapter}
              disabled={tourState.loading}
              title={isLastChapter ? 'Finish tour' : 'Next step'}
              className="inline-flex items-center gap-1 rounded-lg border border-indigo-400/40 bg-indigo-500/25 px-2.5 py-1.5 text-[11px] font-bold text-indigo-100 hover:bg-indigo-500/35 disabled:opacity-45 cursor-pointer transition-colors"
            >
              <SkipForward className="h-3 w-3" />
              {isLastChapter ? 'Finish' : 'Next'}
            </button>

            <button
              type="button"
              data-testid="guided-tour-stop-btn"
              onClick={stopGuidedTour}
              title="Stop tour"
              className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/20 px-2.5 py-1.5 text-[11px] font-bold text-rose-200 hover:bg-rose-500/30 cursor-pointer transition-colors"
            >
              <Square className="h-3 w-3" />
              Stop
            </button>
          </div>
        </div>
      </div>

      {showOverlayDemoCard && (
        <div
          role="status"
          aria-live="polite"
          className="fixed top-[118px] left-1/2 z-[81] w-[min(92vw,480px)] -translate-x-1/2 pointer-events-none"
        >
          {tourDemoStage === 'new_booking' && (
            <div
              data-testid="tour-demo-card-new-booking"
              className="rounded-2xl border border-cyan-400/50 bg-slate-950/95 p-4 text-slate-100 shadow-2xl ring-2 ring-cyan-400/25 backdrop-blur-xl"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-full border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-amber-200">
                    DEMO
                  </span>
                  <span className="inline-flex items-center gap-1 text-xs font-extrabold text-cyan-200">
                    <CalendarCheck2 className="h-3.5 w-3.5 text-cyan-300" />
                    New Booking Confirmed
                  </span>
                </div>
                <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-200">
                  CONFIRMED
                </span>
              </div>
              <div className="mt-2.5 flex items-baseline justify-between gap-2">
                <p className="text-sm font-black text-white">Sam — 3:30 PM, 1 hr</p>
                <span className="text-xs font-semibold text-slate-300">Gentle chime</span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                Sample preview only — no real booking created and no SMS sent.
              </p>
            </div>
          )}

          {tourDemoStage === 'arrival' && (
            <div
              data-testid="tour-demo-card-arrival"
              className="rounded-2xl border border-emerald-400/55 bg-slate-950/95 p-4 text-slate-100 shadow-2xl ring-2 ring-emerald-400/25 backdrop-blur-xl"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-full border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-amber-200">
                    DEMO
                  </span>
                  <span className="inline-flex items-center gap-1 text-xs font-extrabold text-emerald-200">
                    <BellRing className="h-3.5 w-3.5 text-emerald-300" />
                    Client Arrived
                  </span>
                </div>
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-400/60 bg-emerald-500/25 px-2.5 py-0.5 text-[10px] font-black uppercase tracking-wider text-emerald-200">
                  <CheckCircle2 className="h-3 w-3" />
                  ARRIVED
                </span>
              </div>
              <p className="mt-2.5 text-sm font-black text-white">
                Sam — &ldquo;Here at the front door!&rdquo;
              </p>
              <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                Sample preview only — loud siren alerts you at the door; green Arrived counts on Tally.
              </p>
            </div>
          )}

          {tourDemoStage === 'overlap_arrival' && (
            <div
              data-testid="tour-demo-card-overlap"
              className="rounded-2xl border border-amber-400/55 bg-slate-950/95 p-4 text-slate-100 shadow-2xl ring-2 ring-amber-400/25 backdrop-blur-xl"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-full border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-amber-200">
                    DEMO
                  </span>
                  <span className="inline-flex items-center gap-1 text-xs font-extrabold text-amber-200">
                    <Clock className="h-3.5 w-3.5 text-amber-300" />
                    Overlapping Arrival
                  </span>
                </div>
                <span className="rounded-full border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-[10px] font-extrabold text-amber-200">
                  WAITING (IN ROOM DEFERRED)
                </span>
              </div>
              <p className="mt-2.5 text-sm font-black text-white">
                Liam — Waiting (In Room Deferred)
              </p>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-300">
                <span className="rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 font-semibold text-cyan-200">
                  Auto polite wait SMS after 60–90s
                </span>
                <span className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 font-semibold text-amber-200">
                  <VolumeX className="h-3 w-3" />
                  In-Booking Mute active
                </span>
              </div>
              <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400">
                Sample preview only — no real SMS sent. 5-min End of Booking &amp; Urgent Admin alarms still break through.
              </p>
            </div>
          )}
        </div>
      )}
    </>
  );
}
