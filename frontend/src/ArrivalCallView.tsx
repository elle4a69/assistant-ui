import { useEffect, useState } from 'react';
import {
  ArrowRight,
  Mic,
  MicOff,
  PhoneCall,
  PhoneIncoming,
  PhoneOff,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { getArrivalInviteStatus, type ArrivalInviteStatusResponse } from './api';
import {
  resolveAndPersistArrivalInviteToken,
  SESSION_ID_KEY,
  SESSION_TOKEN_KEY,
} from './ArrivalClientView';
import { unlockVoiceRingtoneAudio } from './incomingMessageAlarm';
import { useArrivalVoiceCall } from './useArrivalVoiceCall';

export default function ArrivalCallView() {
  const [inviteToken] = useState<string>(() => {
    if (typeof window === 'undefined') return '';
    return resolveAndPersistArrivalInviteToken(
      window.location.hash,
      window.sessionStorage,
      () => window.history.replaceState(null, '', '/call'),
    );
  });

  const [statusData, setStatusData] = useState<ArrivalInviteStatusResponse | null>(null);
  const [loadingInitial, setLoadingInitial] = useState<boolean>(Boolean(inviteToken));
  const [loadError, setLoadError] = useState<string>(
    inviteToken ? '' : 'This call link is invalid or has expired.',
  );

  // Unlock Web Audio ringtone on first user gesture anywhere on the page
  useEffect(() => {
    const unlock = () => {
      unlockVoiceRingtoneAudio();
    };
    window.addEventListener('pointerdown', unlock, { once: true, passive: true });
    window.addEventListener('keydown', unlock, { once: true, passive: true });
    return () => {
      window.removeEventListener('pointerdown', unlock);
      window.removeEventListener('keydown', unlock);
    };
  }, []);

  useEffect(() => {
    if (!inviteToken) {
      setLoadingInitial(false);
      return;
    }
    let cancelled = false;
    void getArrivalInviteStatus(inviteToken)
      .then(nextStatus => {
        if (cancelled) return;
        setStatusData(nextStatus);
        const resolvedSessionId = nextStatus.sessionId || nextStatus.session?.id || null;
        const resolvedClientToken = nextStatus.clientToken || inviteToken;
        if (resolvedSessionId && resolvedClientToken && typeof window !== 'undefined') {
          window.sessionStorage.setItem(SESSION_ID_KEY, resolvedSessionId);
          window.sessionStorage.setItem(SESSION_TOKEN_KEY, resolvedClientToken);
        }
        setLoadError('');
      })
      .catch(err => {
        if (cancelled) return;
        setLoadError(
          err instanceof Error ? err.message : 'This call link is no longer valid.',
        );
      })
      .finally(() => {
        if (!cancelled) setLoadingInitial(false);
      });
    return () => {
      cancelled = true;
    };
  }, [inviteToken]);

  const sessionId = statusData?.sessionId
    || statusData?.session?.id
    || (typeof window !== 'undefined' ? window.sessionStorage.getItem(SESSION_ID_KEY) : null)
    || null;
  const clientToken = statusData?.clientToken
    || inviteToken
    || (typeof window !== 'undefined' ? window.sessionStorage.getItem(SESSION_TOKEN_KEY) : null)
    || null;

  const bookingStatus = (statusData?.booking?.status || '').toLowerCase();
  const isBookingCancelled = bookingStatus === 'cancelled' || bookingStatus === 'canceled';
  const isClosed = statusData?.windowState === 'closed' || isBookingCancelled;

  const voiceCall = useArrivalVoiceCall({
    role: 'client',
    sessionId,
    clientToken,
    enabled: Boolean(sessionId && clientToken && !isClosed && !loadError),
    iceServers: statusData?.webrtcIceServers,
    forceRelay: statusData?.webrtcForceRelay ?? false,
  });

  const providerName = statusData?.booking?.providerName?.trim() || 'Your provider';
  const isCallActive = voiceCall.phase === 'connecting' || voiceCall.phase === 'connected';
  const isRinging = voiceCall.phase === 'incoming';
  const showOpenAppointmentButton = !isCallActive && !isRinging;

  const openAppointmentPage = () => {
    if (typeof window !== 'undefined') {
      window.location.assign('/arrival');
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-black px-5 py-8 text-white">
      <audio ref={voiceCall.remoteAudioRef} playsInline autoPlay className="hidden" />

      <div className="w-full max-w-md rounded-3xl border border-white/15 bg-zinc-950 p-7 text-center shadow-2xl">
        <div className="mx-auto mb-5 flex h-24 w-24 items-center justify-center rounded-full bg-zinc-900 ring-1 ring-white/10">
          {isRinging ? (
            <div className="relative flex h-20 w-20 items-center justify-center rounded-full bg-emerald-500/20 text-emerald-300">
              <span className="absolute inset-0 animate-ping rounded-full bg-emerald-500/30" />
              <PhoneIncoming className="relative h-10 w-10" />
            </div>
          ) : isCallActive ? (
            <div className="flex h-20 w-20 items-center justify-center rounded-full bg-teal-500/20 text-teal-300">
              <PhoneCall className="h-10 w-10" />
            </div>
          ) : (
            <div className="flex h-20 w-20 items-center justify-center rounded-full bg-zinc-800 text-zinc-400">
              <PhoneOff className="h-9 w-9" />
            </div>
          )}
        </div>

        <p className="text-xs font-bold uppercase tracking-[0.2em] text-zinc-400">
          Private Audio Call
        </p>

        {loadingInitial ? (
          <>
            <h1 className="mt-2 text-2xl font-black text-white">Connecting…</h1>
            <p className="mt-2 text-sm text-zinc-300">Checking your call status.</p>
          </>
        ) : loadError || isClosed ? (
          <>
            <h1 className="mt-2 text-2xl font-black text-white">Link unavailable</h1>
            <p className="mt-2 text-sm text-rose-300">
              {loadError || 'This appointment window is closed or cancelled.'}
            </p>
          </>
        ) : isRinging ? (
          <>
            <h1 className="mt-2 text-2xl font-black text-white">
              {providerName} is calling…
            </h1>
            <p className="mt-2 text-sm text-zinc-300">
              Tap below to answer in your browser — no phone number shared.
            </p>

            <div className="mt-8 flex flex-col gap-3">
              <button
                type="button"
                onClick={() => void voiceCall.answerCall()}
                data-testid="call-page-answer"
                className="inline-flex w-full items-center justify-center gap-2.5 rounded-2xl bg-emerald-600 px-6 py-4 text-base font-black text-white shadow-lg hover:bg-emerald-500 active:scale-[0.99]"
              >
                <PhoneIncoming className="h-5 w-5" /> Tap to Answer
              </button>
              <button
                type="button"
                onClick={() => void voiceCall.declineCall()}
                data-testid="call-page-decline"
                className="inline-flex w-full items-center justify-center gap-2 rounded-2xl bg-rose-600/90 px-6 py-3.5 text-sm font-black text-white hover:bg-rose-500 active:scale-[0.99]"
              >
                <PhoneOff className="h-4 w-4" /> Decline
              </button>
            </div>
          </>
        ) : isCallActive ? (
          <>
            <h1 className="mt-2 text-2xl font-black text-white">{providerName}</h1>
            <p
              data-testid="call-page-status"
              className="mt-2 text-base font-bold text-teal-300"
            >
              {voiceCall.phase === 'connected'
                ? `Connected · ${voiceCall.formattedDuration}`
                : voiceCall.statusLabel}
            </p>

            <div className="mt-8 grid grid-cols-2 gap-3">
              <button
                type="button"
                onClick={voiceCall.toggleMute}
                data-testid="call-page-mute"
                className={`inline-flex items-center justify-center gap-2 rounded-2xl border px-4 py-3.5 text-sm font-bold ${
                  voiceCall.isMuted
                    ? 'border-amber-400/50 bg-amber-500/20 text-amber-200'
                    : 'border-white/15 bg-black text-zinc-200 hover:bg-zinc-900'
                }`}
              >
                {voiceCall.isMuted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                {voiceCall.isMuted ? 'Muted' : 'Mute'}
              </button>
              <button
                type="button"
                onClick={voiceCall.toggleSpeaker}
                data-testid="call-page-speaker"
                className={`inline-flex items-center justify-center gap-2 rounded-2xl border px-4 py-3.5 text-sm font-bold ${
                  voiceCall.speakerEnabled
                    ? 'border-indigo-400/50 bg-indigo-500/20 text-indigo-200'
                    : 'border-white/15 bg-black text-zinc-200 hover:bg-zinc-900'
                }`}
              >
                {voiceCall.speakerEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
                Speaker
              </button>
            </div>

            <button
              type="button"
              onClick={() => void voiceCall.hangUp()}
              data-testid="call-page-hangup"
              className="mt-3 inline-flex w-full items-center justify-center gap-2 rounded-2xl bg-rose-600 px-6 py-4 text-base font-black text-white hover:bg-rose-500 active:scale-[0.99]"
            >
              <PhoneOff className="h-5 w-5" /> Hang Up
            </button>
          </>
        ) : (
          <>
            <h1 className="mt-2 text-2xl font-black text-white">
              {voiceCall.phase === 'ended'
                ? 'Call ended'
                : voiceCall.phase === 'failed'
                  ? 'Call could not connect'
                  : 'No active call right now'}
            </h1>
            <p className="mt-2 text-sm text-zinc-300">
              {voiceCall.error || 'You can open your appointment page to check in or send a message.'}
            </p>
          </>
        )}

        {voiceCall.error && (isRinging || isCallActive) && (
          <div
            role="alert"
            className="mt-4 flex items-center justify-between gap-2 rounded-xl border border-rose-500/30 bg-rose-950/50 px-3 py-2 text-left text-xs font-bold text-rose-200"
          >
            <span>{voiceCall.error}</span>
            <button
              type="button"
              onClick={voiceCall.clearError}
              className="shrink-0 text-rose-300 hover:text-white"
            >
              Dismiss
            </button>
          </div>
        )}

        {showOpenAppointmentButton && !loadingInitial && (
          <button
            type="button"
            onClick={openAppointmentPage}
            data-testid="call-page-open-arrival"
            className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-2xl border border-white/15 bg-white px-5 py-3.5 text-sm font-black text-black hover:bg-zinc-200 active:scale-[0.99]"
          >
            Open Appointment Page <ArrowRight className="h-4 w-4" />
          </button>
        )}
      </div>
    </div>
  );
}
