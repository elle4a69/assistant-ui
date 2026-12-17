import { Loader2, Pause, Play, SkipForward, Sparkles, Square } from 'lucide-react';
import { useVoice } from './VoiceProvider';

export function GuidedTourBanner() {
  const {
    tourState,
    pauseGuidedTour,
    resumeGuidedTour,
    nextGuidedTourChapter,
    stopGuidedTour,
  } = useVoice();

  if (!tourState.active) {
    return null;
  }

  const isLastChapter = tourState.chapterIndex >= tourState.totalChapters - 1;

  return (
    <div
      data-agent-ignore="true"
      data-testid="guided-tour-banner"
      role="region"
      aria-label="Rachel's Guided Tour controls"
      className="fixed top-3 left-1/2 z-[82] w-[min(94vw,540px)] -translate-x-1/2 rounded-2xl border border-indigo-400/40 bg-slate-950/95 px-4 py-3 text-slate-100 shadow-2xl backdrop-blur-xl"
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
            className="mt-1 line-clamp-2 text-xs leading-relaxed text-slate-200/95"
          >
            {tourState.subtitle}
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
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
  );
}
