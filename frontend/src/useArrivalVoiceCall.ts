import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import {
  answerClientArrivalCall,
  answerProviderArrivalCall,
  getClientArrivalCall,
  getProviderArrivalCall,
  hangupClientArrivalCall,
  hangupProviderArrivalCall,
  sendClientArrivalCallIce,
  sendProviderArrivalCallIce,
  startProviderArrivalCallOffer,
  type ArrivalVoiceCallState,
} from './api';
import { startIncomingCallRingtone, unlockVoiceRingtoneAudio } from './incomingMessageAlarm';

export const ICE_CONNECTION_WATCHDOG_MS = 10_000;
export const ICE_CANDIDATE_BATCH_FLUSH_MS = 150;
export const ICE_CANDIDATE_MAX_BATCH = 64;

const DEFAULT_ICE_SERVERS: RTCIceServer[] = [
  {
    urls: [
      'stun:stun.l.google.com:19302',
      'stun:stun.cloudflare.com:3478',
    ],
  },
];

export interface UserHardwareBridge {
  enterCallAudioMode?: (speaker: boolean) => void;
  exitCallAudioMode?: () => void;
  openDeviceReadiness?: () => void;
  openAppSetup?: () => void;
  triggerTestAlarm?: () => void;
  onWebLogout?: () => void;
  getNativeStatusJson?: () => string;
  refreshVoiceTrigger?: (voiceGuardUntilIso?: string | null) => void;
  setKeepScreenOn?: (enabled: boolean) => void;
}

declare global {
  interface Window {
    UserBridge?: UserHardwareBridge;
    UserNativeBridge?: UserHardwareBridge;
    EmployeeBridge?: UserHardwareBridge;
    EmployeeNativeBridge?: UserHardwareBridge;
  }
}

export function getUserNativeBridge(): UserHardwareBridge | null {
  if (typeof window === 'undefined') return null;
  return window.UserBridge ?? window.UserNativeBridge ?? window.EmployeeBridge ?? window.EmployeeNativeBridge ?? null;
}

export function formatCallDuration(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export type VoiceCallPhase =
  | 'idle'
  | 'starting'
  | 'ringing'
  | 'incoming'
  | 'connecting'
  | 'connected'
  | 'ended'
  | 'failed';

export interface UseArrivalVoiceCallOptions {
  role: 'provider' | 'client';
  sessionId: string | null;
  clientToken?: string | null;
  enabled: boolean;
  iceServers?: RTCIceServer[];
  forceRelay?: boolean;
}

export interface ArrivalVoiceCallController {
  phase: VoiceCallPhase;
  activeCall: ArrivalVoiceCallState | null;
  isMuted: boolean;
  speakerEnabled: boolean;
  durationSeconds: number;
  formattedDuration: string;
  error: string;
  statusLabel: string;
  smsWakeSent: boolean;
  remoteAudioRef: RefObject<HTMLAudioElement>;
  startCall: () => Promise<void>;
  answerCall: () => Promise<void>;
  declineCall: () => Promise<void>;
  hangUp: () => Promise<void>;
  toggleMute: () => void;
  toggleSpeaker: () => void;
  clearError: () => void;
}

function candidateKey(candidate: Record<string, unknown>): string {
  return JSON.stringify({
    candidate: candidate.candidate ?? '',
    sdpMid: candidate.sdpMid ?? null,
    sdpMLineIndex: candidate.sdpMLineIndex ?? null,
  });
}

export function useArrivalVoiceCall({
  role,
  sessionId,
  clientToken,
  enabled,
  iceServers,
  forceRelay = false,
}: UseArrivalVoiceCallOptions): ArrivalVoiceCallController {
  const [phase, setPhase] = useState<VoiceCallPhase>('idle');
  const [activeCall, setActiveCall] = useState<ArrivalVoiceCallState | null>(null);
  const [isMuted, setIsMuted] = useState(false);
  const [speakerEnabled, setSpeakerEnabled] = useState(role === 'client');
  const [durationSeconds, setDurationSeconds] = useState(0);
  const [error, setError] = useState('');
  const [smsWakeSent, setSmsWakeSent] = useState(false);

  const remoteAudioRef = useRef<HTMLAudioElement>(null);
  const pcRef = useRef<RTCPeerConnection | null>(null);
  const localStreamRef = useRef<MediaStream | null>(null);
  const activeCallIdRef = useRef<string | null>(null);
  const phaseRef = useRef<VoiceCallPhase>('idle');
  const speakerRef = useRef<boolean>(role === 'client');

  const remoteDescAppliedRef = useRef(false);
  const appliedRemoteCandidatesRef = useRef<Set<string>>(new Set());
  const pendingRemoteCandidatesRef = useRef<Record<string, unknown>[]>([]);

  const outboundCandidatesRef = useRef<Record<string, unknown>[]>([]);
  const iceFlushTimerRef = useRef<number | null>(null);
  const iceWatchdogTimerRef = useRef<number | null>(null);
  const connectedSinceMsRef = useRef<number | null>(null);
  const nativeAudioActiveRef = useRef(false);

  phaseRef.current = phase;
  speakerRef.current = speakerEnabled;

  const resolvedIceServers = useMemo<RTCIceServer[]>(() => {
    if (Array.isArray(iceServers) && iceServers.length > 0) {
      return iceServers;
    }
    return DEFAULT_ICE_SERVERS;
  }, [iceServers]);

  const clearIceWatchdog = useCallback(() => {
    if (iceWatchdogTimerRef.current !== null) {
      window.clearTimeout(iceWatchdogTimerRef.current);
      iceWatchdogTimerRef.current = null;
    }
  }, []);

  const clearIceFlushTimer = useCallback(() => {
    if (iceFlushTimerRef.current !== null) {
      window.clearTimeout(iceFlushTimerRef.current);
      iceFlushTimerRef.current = null;
    }
  }, []);

  const exitNativeAudioIfNeeded = useCallback(() => {
    if (!nativeAudioActiveRef.current) return;
    nativeAudioActiveRef.current = false;
    try {
      getUserNativeBridge()?.exitCallAudioMode?.();
    } catch {
      // Native bridge errors must not break WebRTC cleanup.
    }
  }, []);

  const enterNativeAudio = useCallback((speaker: boolean) => {
    nativeAudioActiveRef.current = true;
    try {
      getUserNativeBridge()?.enterCallAudioMode?.(speaker);
    } catch {
      // Ignore outside Android WebView.
    }
  }, []);

  const unlockAudioElementSynchronously = useCallback(() => {
    const audioEl = remoteAudioRef.current;
    if (!audioEl) return;
    audioEl.setAttribute('playsinline', 'true');
    audioEl.autoplay = true;
    audioEl.muted = false;
    try {
      const playPromise = audioEl.play();
      if (playPromise && typeof playPromise.catch === 'function') {
        playPromise.catch(() => {
          // Stream is not attached yet; gesture unlock still primes WebKit playback.
        });
      }
    } catch {
      // Ignore synchronous DOM play errors before srcObject attachment.
    }
  }, []);

  const releaseMediaAndPeer = useCallback(() => {
    clearIceWatchdog();
    clearIceFlushTimer();
    outboundCandidatesRef.current = [];
    pendingRemoteCandidatesRef.current = [];
    appliedRemoteCandidatesRef.current.clear();
    remoteDescAppliedRef.current = false;
    connectedSinceMsRef.current = null;

    if (pcRef.current) {
      try {
        pcRef.current.onicecandidate = null;
        pcRef.current.ontrack = null;
        pcRef.current.oniceconnectionstatechange = null;
        pcRef.current.onconnectionstatechange = null;
        pcRef.current.close();
      } catch {
        // Ignore already-closed peer connection.
      }
      pcRef.current = null;
    }

    if (localStreamRef.current) {
      for (const track of localStreamRef.current.getTracks()) {
        try {
          track.stop();
        } catch {
          // Ignore track stop errors.
        }
      }
      localStreamRef.current = null;
    }

    const audioEl = remoteAudioRef.current;
    if (audioEl) {
      try {
        audioEl.pause();
        audioEl.srcObject = null;
      } catch {
        // Ignore audio element reset errors.
      }
    }

    exitNativeAudioIfNeeded();
  }, [clearIceFlushTimer, clearIceWatchdog, exitNativeAudioIfNeeded]);

  const sendHangupBestEffort = useCallback(async (callId: string | null) => {
    if (!sessionId || !callId) return;
    try {
      if (role === 'provider') {
        await hangupProviderArrivalCall(sessionId, callId);
      } else if (clientToken) {
        await hangupClientArrivalCall(sessionId, clientToken, callId);
      }
    } catch {
      // Remote call may already be ended/expired.
    }
  }, [clientToken, role, sessionId]);

  const triggerWatchdogFailure = useCallback((reason?: string) => {
    const failedCallId = activeCallIdRef.current;
    activeCallIdRef.current = null;
    releaseMediaAndPeer();
    setActiveCall(null);
    setIsMuted(false);
    setDurationSeconds(0);
    setPhase('failed');
    setError(
      reason
        || 'Voice connection could not be established within 10 seconds — use text chat below or check TURN relay settings.',
    );
    void sendHangupBestEffort(failedCallId);
  }, [releaseMediaAndPeer, sendHangupBestEffort]);

  const armIceWatchdog = useCallback(() => {
    if (iceWatchdogTimerRef.current !== null) return;
    iceWatchdogTimerRef.current = window.setTimeout(() => {
      iceWatchdogTimerRef.current = null;
      const pc = pcRef.current;
      const iceState = pc?.iceConnectionState;
      const connState = pc?.connectionState;
      if (
        iceState === 'connected'
        || iceState === 'completed'
        || connState === 'connected'
      ) {
        return;
      }
      triggerWatchdogFailure();
    }, ICE_CONNECTION_WATCHDOG_MS);
  }, [triggerWatchdogFailure]);

  const flushOutboundCandidates = useCallback(async () => {
    clearIceFlushTimer();
    const callId = activeCallIdRef.current;
    if (!sessionId || !callId || outboundCandidatesRef.current.length === 0) {
      return;
    }
    if (role === 'client' && !clientToken) return;

    const batch = outboundCandidatesRef.current.splice(0, ICE_CANDIDATE_MAX_BATCH);
    try {
      if (role === 'provider') {
        await sendProviderArrivalCallIce(sessionId, callId, batch);
      } else if (clientToken) {
        await sendClientArrivalCallIce(sessionId, clientToken, callId, batch);
      }
    } catch (err) {
      // Do not drop remaining candidates silently if more are queued; surface fatal auth/410 errors via poll.
      console.warn('ICE candidate batch dispatch failed:', err);
    }

    if (outboundCandidatesRef.current.length > 0 && activeCallIdRef.current === callId) {
      iceFlushTimerRef.current = window.setTimeout(() => {
        void flushOutboundCandidates();
      }, ICE_CANDIDATE_BATCH_FLUSH_MS);
    }
  }, [clearIceFlushTimer, clientToken, role, sessionId]);

  const queueOutboundCandidate = useCallback((candidate: RTCIceCandidate) => {
    const serialized = candidate.toJSON() as unknown as Record<string, unknown>;
    if (!serialized || !serialized.candidate) return;
    if (outboundCandidatesRef.current.length < ICE_CANDIDATE_MAX_BATCH * 2) {
      outboundCandidatesRef.current.push(serialized);
    }
    if (!activeCallIdRef.current) return;
    if (outboundCandidatesRef.current.length >= ICE_CANDIDATE_MAX_BATCH) {
      void flushOutboundCandidates();
      return;
    }
    if (iceFlushTimerRef.current === null) {
      iceFlushTimerRef.current = window.setTimeout(() => {
        void flushOutboundCandidates();
      }, ICE_CANDIDATE_BATCH_FLUSH_MS);
    }
  }, [flushOutboundCandidates]);

  const drainPendingRemoteCandidates = useCallback(async (pc: RTCPeerConnection) => {
    if (!pc.remoteDescription || pendingRemoteCandidatesRef.current.length === 0) return;
    const queued = pendingRemoteCandidatesRef.current.splice(0);
    for (const raw of queued) {
      try {
        await pc.addIceCandidate(new RTCIceCandidate(raw as RTCIceCandidateInit));
      } catch (err) {
        console.warn('Failed to apply remote ICE candidate:', err);
      }
    }
  }, []);

  const ingestRemoteCandidates = useCallback(async (candidates: Record<string, unknown>[] | undefined) => {
    if (!Array.isArray(candidates) || candidates.length === 0) return;
    for (const item of candidates) {
      if (!item || typeof item !== 'object') continue;
      const key = candidateKey(item);
      if (appliedRemoteCandidatesRef.current.has(key)) continue;
      appliedRemoteCandidatesRef.current.add(key);
      pendingRemoteCandidatesRef.current.push(item);
    }
    if (pcRef.current && remoteDescAppliedRef.current) {
      await drainPendingRemoteCandidates(pcRef.current);
    }
  }, [drainPendingRemoteCandidates]);

  const createConfiguredPeerConnection = useCallback((stream: MediaStream): RTCPeerConnection => {
    if (typeof RTCPeerConnection === 'undefined') {
      throw new Error('Voice calling is not supported in this browser.');
    }
    const config: RTCConfiguration = {
      iceServers: resolvedIceServers,
      iceTransportPolicy: forceRelay ? 'relay' : 'all',
    };
    const pc = new RTCPeerConnection(config);
    for (const track of stream.getAudioTracks()) {
      pc.addTrack(track, stream);
    }

    pc.onicecandidate = event => {
      if (event.candidate) {
        queueOutboundCandidate(event.candidate);
      }
    };

    pc.ontrack = event => {
      const remoteStream = event.streams?.[0] || new MediaStream([event.track]);
      const audioEl = remoteAudioRef.current;
      if (audioEl) {
        audioEl.srcObject = remoteStream;
        const playPromise = audioEl.play();
        if (playPromise && typeof playPromise.catch === 'function') {
          playPromise.catch(() => {
            setError('Tap Speaker or Unmute to hear call audio on this device.');
          });
        }
      }
    };

    const handleStateTransition = () => {
      const iceState = pc.iceConnectionState;
      const connState = pc.connectionState;
      if (
        iceState === 'connected'
        || iceState === 'completed'
        || connState === 'connected'
      ) {
        clearIceWatchdog();
        if (connectedSinceMsRef.current === null) {
          connectedSinceMsRef.current = Date.now();
        }
        setPhase('connected');
        setError('');
        return;
      }

      if (iceState === 'failed' || connState === 'failed') {
        triggerWatchdogFailure(
          'Voice connection failed (NAT/firewall blocked direct audio) — use text chat below or configure TURN relay.',
        );
        return;
      }

      if (iceState === 'checking' || iceState === 'disconnected' || connState === 'connecting') {
        if (phaseRef.current !== 'connected') {
          setPhase('connecting');
        }
        armIceWatchdog();
      }
    };

    pc.oniceconnectionstatechange = handleStateTransition;
    pc.onconnectionstatechange = handleStateTransition;
    return pc;
  }, [armIceWatchdog, clearIceWatchdog, forceRelay, queueOutboundCandidate, resolvedIceServers, triggerWatchdogFailure]);

  const acquireAudioStream = useCallback(async (): Promise<MediaStream> => {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
      throw new Error('Microphone access is not available in this browser (HTTPS required).');
    }
    try {
      return await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    } catch {
      throw new Error('Microphone permission was denied or no microphone is available.');
    }
  }, []);

  const startCall = useCallback(async () => {
    if (role === 'client') {
      setError('Only the provider can initiate a voice call.');
      return;
    }
    if (!sessionId) return;
    if (
      phaseRef.current === 'starting'
      || phaseRef.current === 'ringing'
      || phaseRef.current === 'connecting'
      || phaseRef.current === 'connected'
    ) {
      return;
    }

    // Synchronous gesture unlock required for iOS Safari + Android communication focus
    unlockAudioElementSynchronously();
    unlockVoiceRingtoneAudio();
    enterNativeAudio(speakerRef.current);

    releaseMediaAndPeer();
    enterNativeAudio(speakerRef.current);
    setError('');
    setSmsWakeSent(false);
    setIsMuted(false);
    setDurationSeconds(0);
    setPhase('starting');

    try {
      const stream = await acquireAudioStream();
      localStreamRef.current = stream;
      const pc = createConfiguredPeerConnection(stream);
      pcRef.current = pc;

      const offer = await pc.createOffer({ offerToReceiveAudio: true, offerToReceiveVideo: false });
      await pc.setLocalDescription(offer);
      const localSdp = pc.localDescription?.sdp || offer.sdp || '';
      if (!localSdp) {
        throw new Error('Could not generate WebRTC audio offer.');
      }

      const created = await startProviderArrivalCallOffer(sessionId, localSdp);

      if (!created.call) {
        throw new Error('Server did not return an active voice call session.');
      }

      activeCallIdRef.current = created.call.id;
      setActiveCall(created.call);
      setSmsWakeSent(Boolean(created.call.smsWakeSent || created.smsWakeSent));
      setPhase('ringing');
      await flushOutboundCandidates();
    } catch (err) {
      releaseMediaAndPeer();
      setActiveCall(null);
      setPhase('failed');
      setError(err instanceof Error ? err.message : 'Could not start voice call.');
    }
  }, [
    acquireAudioStream,
    createConfiguredPeerConnection,
    enterNativeAudio,
    flushOutboundCandidates,
    releaseMediaAndPeer,
    role,
    sessionId,
    unlockAudioElementSynchronously,
  ]);

  const answerCall = useCallback(async () => {
    if (!sessionId || !activeCall || !activeCall.offerSdp) {
      setError('Incoming call offer is no longer available.');
      return;
    }
    if (role === 'client' && !clientToken) {
      setError('Arrival session token is missing.');
      return;
    }

    // Synchronous gesture unlock required for iOS Safari + Android communication focus
    unlockAudioElementSynchronously();
    unlockVoiceRingtoneAudio();
    enterNativeAudio(speakerRef.current);

    const incomingCall = activeCall;
    releaseMediaAndPeer();
    enterNativeAudio(speakerRef.current);
    activeCallIdRef.current = incomingCall.id;
    setError('');
    setIsMuted(false);
    setDurationSeconds(0);
    setPhase('connecting');

    try {
      const stream = await acquireAudioStream();
      localStreamRef.current = stream;
      const pc = createConfiguredPeerConnection(stream);
      pcRef.current = pc;

      await pc.setRemoteDescription(new RTCSessionDescription({ type: 'offer', sdp: incomingCall.offerSdp! }));
      remoteDescAppliedRef.current = true;

      const remoteList = role === 'provider'
        ? incomingCall.clientCandidates
        : incomingCall.providerCandidates;
      await ingestRemoteCandidates(remoteList);

      const answer = await pc.createAnswer();
      await pc.setLocalDescription(answer);
      const localSdp = pc.localDescription?.sdp || answer.sdp || '';
      if (!localSdp) {
        throw new Error('Could not generate WebRTC audio answer.');
      }

      // Enforce strict 10-second fail-closed ICE connection watchdog
      armIceWatchdog();

      const answered = role === 'provider'
        ? await answerProviderArrivalCall(sessionId, incomingCall.id, localSdp)
        : await answerClientArrivalCall(sessionId, clientToken || '', incomingCall.id, localSdp);

      if (answered.call) {
        setActiveCall(answered.call);
      }
      await flushOutboundCandidates();
    } catch (err) {
      const failedId = activeCallIdRef.current;
      activeCallIdRef.current = null;
      releaseMediaAndPeer();
      setActiveCall(null);
      setPhase('failed');
      setError(err instanceof Error ? err.message : 'Could not answer voice call.');
      void sendHangupBestEffort(failedId);
    }
  }, [
    acquireAudioStream,
    activeCall,
    armIceWatchdog,
    clientToken,
    createConfiguredPeerConnection,
    enterNativeAudio,
    flushOutboundCandidates,
    ingestRemoteCandidates,
    releaseMediaAndPeer,
    role,
    sendHangupBestEffort,
    sessionId,
    unlockAudioElementSynchronously,
  ]);

  const declineCall = useCallback(async () => {
    const targetId = activeCall?.id || activeCallIdRef.current;
    activeCallIdRef.current = null;
    releaseMediaAndPeer();
    setActiveCall(null);
    setPhase('idle');
    setError('');
    await sendHangupBestEffort(targetId || null);
  }, [activeCall, releaseMediaAndPeer, sendHangupBestEffort]);

  const hangUp = useCallback(async () => {
    const targetId = activeCallIdRef.current || activeCall?.id || null;
    activeCallIdRef.current = null;
    releaseMediaAndPeer();
    setActiveCall(null);
    setIsMuted(false);
    setDurationSeconds(0);
    setPhase('ended');
    await sendHangupBestEffort(targetId);
  }, [activeCall, releaseMediaAndPeer, sendHangupBestEffort]);

  const toggleMute = useCallback(() => {
    const stream = localStreamRef.current;
    setIsMuted(prev => {
      const next = !prev;
      if (stream) {
        for (const track of stream.getAudioTracks()) {
          track.enabled = !next;
        }
      }
      return next;
    });
  }, []);

  const toggleSpeaker = useCallback(() => {
    setSpeakerEnabled(prev => {
      const next = !prev;
      if (
        phaseRef.current === 'starting'
        || phaseRef.current === 'ringing'
        || phaseRef.current === 'connecting'
        || phaseRef.current === 'connected'
      ) {
        enterNativeAudio(next);
      }
      return next;
    });
  }, [enterNativeAudio]);

  const clearError = useCallback(() => {
    setError('');
    if (phaseRef.current === 'failed' || phaseRef.current === 'ended') {
      setPhase('idle');
    }
  }, []);

  // Poll call signaling state only while tab/webview is visible
  const syncSignalingState = useCallback(async () => {
    if (!enabled || !sessionId) return;
    if (role === 'client' && !clientToken) return;
    if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return;

    try {
      const snapshot = role === 'provider'
        ? await getProviderArrivalCall(sessionId)
        : await getClientArrivalCall(sessionId, clientToken || '');
      const remote = snapshot.call;

      if (!remote || ['ended', 'declined', 'missed'].includes(remote.status)) {
        if (activeCallIdRef.current || phaseRef.current === 'incoming') {
          const prevStatus = remote?.status;
          activeCallIdRef.current = null;
          releaseMediaAndPeer();
          setActiveCall(null);
          setIsMuted(false);
          setDurationSeconds(0);
          if (prevStatus === 'declined') {
            setPhase('ended');
            setError('Call was declined.');
          } else if (prevStatus === 'missed') {
            setPhase('ended');
            setError('No answer — you can leave a text message below.');
          } else {
            setPhase('ended');
          }
        }
        return;
      }

      // Multi-tab answer support: stop ringing if another tab/view answered the incoming call
      if (
        remote.status === 'connected'
        && !pcRef.current
        && phaseRef.current === 'incoming'
      ) {
        activeCallIdRef.current = null;
        releaseMediaAndPeer();
        setActiveCall(null);
        setIsMuted(false);
        setDurationSeconds(0);
        setPhase('idle');
        return;
      }

      setActiveCall(remote);
      if (remote.smsWakeSent) {
        setSmsWakeSent(true);
      }

      // Incoming call from the opposite party while we are idle/ended/failed
      if (
        remote.status === 'ringing'
        && remote.caller !== role
        && !pcRef.current
      ) {
        activeCallIdRef.current = remote.id;
        if (phaseRef.current !== 'incoming') {
          setError('');
          setPhase('incoming');
        }
        return;
      }

      // Outbound call answered by remote party
      if (
        pcRef.current
        && activeCallIdRef.current === remote.id
        && remote.caller === role
        && remote.answerSdp
        && !remoteDescAppliedRef.current
      ) {
        await pcRef.current.setRemoteDescription(
          new RTCSessionDescription({ type: 'answer', sdp: remote.answerSdp }),
        );
        remoteDescAppliedRef.current = true;
        if (phaseRef.current === 'ringing') {
          setPhase('connecting');
        }
        armIceWatchdog();
      }

      // Apply remote ICE candidates for active peer connection
      if (pcRef.current && activeCallIdRef.current === remote.id) {
        const remoteList = role === 'provider'
          ? remote.clientCandidates
          : remote.providerCandidates;
        await ingestRemoteCandidates(remoteList);
      }
    } catch {
      // Transient poll errors do not drop an established peer connection.
    }
  }, [
    armIceWatchdog,
    clientToken,
    enabled,
    ingestRemoteCandidates,
    releaseMediaAndPeer,
    role,
    sessionId,
  ]);

  useEffect(() => {
    if (!enabled || !sessionId) return undefined;
    void syncSignalingState();
    const intervalMs = (
      phase === 'ringing'
      || phase === 'incoming'
      || phase === 'connecting'
      || phase === 'connected'
    ) ? 1000 : 2000;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void syncSignalingState();
      }
    }, intervalMs);
    const handleVis = () => {
      if (document.visibilityState === 'visible') {
        void syncSignalingState();
      }
    };
    document.addEventListener('visibilitychange', handleVis);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', handleVis);
    };
  }, [enabled, phase, sessionId, syncSignalingState]);

  // Play gentle dual-tone ringtone + vibration while an incoming call is ringing
  useEffect(() => {
    if (phase !== 'incoming') return undefined;
    return startIncomingCallRingtone();
  }, [phase]);

  // Live call duration timer
  useEffect(() => {
    if (phase !== 'connected') return undefined;
    if (connectedSinceMsRef.current === null) {
      connectedSinceMsRef.current = Date.now();
    }
    const tick = () => {
      if (connectedSinceMsRef.current !== null) {
        setDurationSeconds(Math.floor((Date.now() - connectedSinceMsRef.current) / 1000));
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [phase]);

  // Clean up if sessionId changes or hook unmounts
  useEffect(() => {
    return () => {
      const openCallId = activeCallIdRef.current;
      activeCallIdRef.current = null;
      releaseMediaAndPeer();
      if (openCallId && sessionId) {
        void sendHangupBestEffort(openCallId);
      }
    };
  }, [releaseMediaAndPeer, sendHangupBestEffort, sessionId]);

  const statusLabel = useMemo(() => {
    switch (phase) {
      case 'starting':
        return 'Preparing microphone…';
      case 'ringing':
        return smsWakeSent
          ? 'Ringing (SMS wake-up link sent)…'
          : 'Ringing…';
      case 'incoming':
        return role === 'provider'
          ? 'Incoming customer voice call'
          : 'Incoming voice call';
      case 'connecting':
        return 'Connecting encrypted audio…';
      case 'connected':
        return `Connected · ${formatCallDuration(durationSeconds)}`;
      case 'ended':
        return 'Call ended';
      case 'failed':
        return 'Call connection failed';
      default:
        return 'Anonymized voice call ready';
    }
  }, [durationSeconds, phase, role, smsWakeSent]);

  return {
    phase,
    activeCall,
    isMuted,
    speakerEnabled,
    durationSeconds,
    formattedDuration: formatCallDuration(durationSeconds),
    error,
    statusLabel,
    smsWakeSent,
    remoteAudioRef,
    startCall,
    answerCall,
    declineCall,
    hangUp,
    toggleMute,
    toggleSpeaker,
    clearError,
  };
}
