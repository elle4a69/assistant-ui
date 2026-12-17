export {
  AgentProvider,
  UiAgentProvider,
  useAgent,
  SPEEDS,
  type AgentContextValue,
  type AgentLogItem,
  type AgentMessageItem,
  type AgentSendOptions,
  type AgentSpeed,
  type CursorState,
  type HighlightState,
  type TourStepOptions,
  type UiAgentProviderProps,
  type UiAgentRole,
} from './AgentProvider';
export {
  VoiceProvider,
  useVoice,
  OPENAI_LIVE_VOICES,
  SLEEP_OPTIONS,
  type BackendDiagnosticReport,
  type GuidedTourState,
  type VoiceContextValue,
  type VoiceStartOptions,
  type VoiceState,
} from './VoiceProvider';
export { GhostCursor } from './GhostCursor';
export { GuidedTourBanner } from './GuidedTourBanner';
export { RachelDiagnosticsModal } from './RachelDiagnosticsModal';
export { UiAgentWidget } from './UiAgentWidget';
export {
  DIAGNOSTIC_MODE_TRIGGER_RE,
  isDiagnosticModeRequest,
  recordRachelDiagEvent,
  getRachelDiagEvents,
  clearRachelDiagEvents,
  runRachelDiagnostics,
  formatDiagnosticsMarkdown,
  type DiagStatus,
  type RachelDiagCheck,
  type RachelDiagEvent,
  type RachelDiagReport,
  type RunRachelDiagnosticsOptions,
} from './diagnostics';
export {
  scanPage,
  findByRef,
  labelFor,
  refOf,
  type PageState,
  type RouteInfo,
  type ScannedElement,
} from './scanner';
export {
  createExecutor,
  realClick,
  type ActionResult,
  type AgentAction,
  type ExecutorUi,
} from './executor';
export { streamChat, type StreamChatResult } from './stream';
export {
  startOpenAILive,
  type OpenAILiveConnection,
  type OpenAILiveOptions,
  type SpeakAndWaitOptions,
  type SpeakAndWaitResult,
} from './openaiLive';
export {
  DEMO_QUESTION_ANSWER_TEXT,
  GUIDED_TOUR_CHAPTERS,
  GUIDED_TOUR_TRIGGER_RE,
  GUIDED_TOUR_TTS_INSTRUCTIONS,
  isGuidedTourRequest,
  type GuidedTourBeat,
  type GuidedTourChapter,
  type TourDemoStage,
} from './guidedTour';
export {
  isScreenWakeLockSupported,
  createScreenWakeLockController,
  type ScreenWakeLockController,
} from './wakeLock';
