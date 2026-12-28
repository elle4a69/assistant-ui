import React, { useState, useEffect, useCallback, useRef } from 'react';
import DemoSandboxModal from './DemoSandboxModal';
import {
  getSettings,
  API_BASE,
  getProviderAvatarUrl,
  uploadProviderAvatar,
  deleteProviderAvatar,
  getParkingImageUrl,
  getParkingImageSettings,
  uploadParkingImage,
  deleteParkingImage,
  getAiPhotos,
  uploadAiPhoto,
  updateAiPhoto,
  deleteAiPhoto,
  AiPhotoItem,
  getLandingMedia,
  uploadLandingMedia,
  deleteLandingMedia,
  LandingMediaItem,
  downloadMessagesCsv,
  updateSettings,
  getBusinessVariables,
  saveBusinessVariables,
  BusinessVariable,
  listKnowledgeFiles,
  createManualLearning,
  listLearnedInformation,
  updateLearnedInformation,
  approveLearnedInformation,
  approvePendingLearnedInformation,
  approveSelectedLearnedInformation,
  previewSmsPairLearnings,
  importSmsPairLearningCandidates,
  redraftLearnedInformation,
  redraftPendingLearnedInformation,
  moveAllLearnedInformationToReview,
  archiveLearnedInformation,
  deleteLearnedInformation,
  uploadKnowledgeFile,
  uploadCredentialsFile,
  KnowledgeFile,
  ManualLearningEntry,
  LearnedInformationEntry,
  KnowledgeCuratorState,
  KnowledgeCuratorProposal,
  SmsLearningPreview,
  getKnowledgeCuratorState,
  runKnowledgeCurator,
  resolveKnowledgeCuratorProposal,
  KnowledgeCuratorResolution,
  getKnowledgeFile,
  saveKnowledgeFile,
  deleteKnowledgeFile,
  searchKnowledgeFile,
  purgeKnowledgeFile,
  SearchResultItem,
  getServices,
  saveServices,
  getServiceAddons,
  saveServiceAddons,
  ServiceAddon,
  getSmsTemplate,
  saveSmsTemplate,
  getBookingReminderConfig,
  saveBookingReminderConfig,
  BookingReminderConfig,
  getAvailabilityConfig,
  saveAvailabilityConfig,
  AvailabilityConfig,
  Service,
  getWorkingHours,
  saveWorkingHours,
  WorkingHourEntry,
  getMobileMessageConfig,
  saveMobileMessageConfig,
  DEFAULT_ARRIVAL_WELCOME_MESSAGE,
  DEFAULT_VOICE_TRIGGER_PHRASE,
  DEFAULT_VOICE_TRIGGER_MESSAGE_1,
  DEFAULT_VOICE_TRIGGER_MESSAGE_2,
  getUserAppSettings,
  saveUserAppSettings,
  getAdminUserDiagnostics,
  UserAppSettings,
  UserLoginHistoryItem,
  UserAppDiagnosticCategory,
  UserAppDiagnosticItem,
  getQARules,
  saveQARules,
  QARule,
  getFirstContactAutoresponder,
  saveFirstContactAutoresponder,
  FirstContactAutoresponderConfig,
  FirstContactAutoresponderSettings,
  clearPendingDrafts,
  clearReviewOnlyThreads,
  listBlockedContacts,
  unblockContact,
  BlockedContact,
  sendBulkSms,
  BulkSmsResult,
  BulkSmsCampaign,
  BulkSmsCampaignRecipient,
  BulkSmsOptOutItem,
  BulkSmsAudiencePreview,
  BulkSmsAudienceRecipient,
  previewBulkSmsAudience,
  fetchBulkSmsCampaigns,
  fetchBulkSmsCampaignDetail,
  pauseBulkSmsCampaign,
  resumeBulkSmsCampaign,
  cancelBulkSmsCampaign,
  retryFailedBulkSmsCampaign,
  fetchBulkSmsOptOuts,
  addBulkSmsOptOut,
  removeBulkSmsOptOut,
  getDailyAgentNote,
  saveDailyAgentNote,
  DailyAgentNoteExpiryPreset,
  silenceUserPhoneAlarm,
  triggerAdminTestNotifications,
  startAdminGuidedNotificationTest,
  getAdminTestNotificationsStatus,
  UserNotificationTestRunItem,
  TestNotificationTriggerType,
  AssistantSimulationResponse,
  runAdminAssistantSimulation,
} from './api';
import {
  Key,
  Cpu,
  FileText,
  Calendar,
  UploadCloud,
  CheckCircle2,
  AlertCircle,
  Terminal,
  RefreshCw,
  File,
  Edit,
  Trash2,
  Search,
  X,
  BookOpen,
  DollarSign,
  Sliders,
  Globe,
  Plus,
  MessageSquare,
  Copy,
  Check,
  GripVertical,
  Eye,
  EyeOff,
  BellRing,
  Volume2,
  Download,
  Ban,
  Send,
  PhoneCall,
  Smartphone,
  Image,
  Pause,
  Play,
  XCircle,
  RotateCcw,
  Clock,
  ChevronDown,
  ChevronUp,
  ShieldCheck,
} from 'lucide-react';
import {
  getIncomingAlarmSettings,
  playAirRaidSiren,
  setIncomingAlarmEnabled,
  setIncomingAlarmVolume,
  stopIncomingAlarm,
  unlockIncomingAlarmAudio
} from './incomingMessageAlarm';
import OperationsAIChat from './OperationsAIChat';

const BUILT_IN_TEMPLATE_VARIABLES = [
  { key: 'current_time', token: '{current_time}', label: 'Current business time', scope: 'AI prompts', description: 'Current business time', required: false, required_status: 'optional' },
  { key: 'message', token: '{message}', label: 'Customer message', scope: 'User prompt', description: 'Incoming customer message text', required: true, required_status: 'required' },
  { key: 'knowledge', token: '{knowledge}', label: 'Live business context', scope: 'User prompt', description: 'Retrieved knowledge context', required: false, required_status: 'optional' },
  { key: 'slots', token: '{slots}', label: 'Calendar availability', scope: 'User prompt', description: 'Available calendar slots', required: false, required_status: 'optional' },
  { key: 'name', token: '{name}', label: 'Customer name', scope: 'Booking confirmation', description: 'Customer full or first name', required: true, required_status: 'required' },
  { key: 'service', token: '{service}', label: 'Booked service', scope: 'Booking confirmation', description: 'Selected service name', required: true, required_status: 'required' },
  { key: 'time', token: '{time}', label: 'Booking time', scope: 'Booking confirmation', description: 'Confirmed appointment time', required: true, required_status: 'required' },
  { key: 'when', token: '{when}', label: 'Relative booking phrase', scope: 'Booking confirmation / reminder', description: 'Natural relative date and time (e.g., for tonight at 9:30 PM, on Friday afternoon at 3:00 PM)', required: false, required_status: 'optional' },
  { key: 'when_day_part', token: '{when_day_part}', label: 'Relative day & part of day', scope: 'Booking confirmation / reminder', description: 'Natural relative day and part of day without clock time (e.g., this afternoon, tonight, tomorrow Thursday morning)', required: false, required_status: 'optional' },
  { key: 'clock_time', token: '{clock_time}', label: 'Booking clock time', scope: 'Booking confirmation / reminder', description: 'Appointment clock time (e.g., 3:00 PM)', required: false, required_status: 'optional' },
  { key: 'day', token: '{day}', label: 'Booking weekday', scope: 'Booking confirmation / reminder', description: 'Appointment weekday name (e.g., Friday)', required: false, required_status: 'optional' },
  { key: 'date', token: '{date}', label: 'Booking short date', scope: 'Booking confirmation / reminder', description: 'Appointment short date (e.g., 15 Apr)', required: false, required_status: 'optional' },
  { key: 'line_information_url', token: '{line_information_url}', label: 'Line information / bio URL', scope: 'SMS Line Profile', description: 'Customer-facing bio/info URL configured per SMS line', required: false, required_status: 'optional' },
  { key: 'line_provider_name', token: '{line_provider_name}', label: 'Line provider name', scope: 'SMS Line Profile', description: 'Provider name configured per SMS line', required: false, required_status: 'optional' },
];

const DEFAULT_BUSINESS_VARIABLES: BusinessVariable[] = [
  { key: 'provider_name', token: '{provider_name}', label: 'Provider name', value: '', description: 'Name of the service provider or practitioner', required: true, required_status: 'required' },
  { key: 'business_name', token: '{business_name}', label: 'Business name', value: '', description: 'Trading name of the business', required: false, required_status: 'optional' },
  { key: 'street_address', token: '{street_address}', label: 'Street address', value: '', description: 'Physical street address for appointments', required: false, required_status: 'optional' },
  { key: 'suburb', token: '{suburb}', label: 'Suburb', value: '', description: 'Locality or suburb for location inquiries', required: true, required_status: 'required' },
  { key: 'state', token: '{state}', label: 'State', value: '', description: 'State or territory', required: false, required_status: 'optional' },
  { key: 'postcode', token: '{postcode}', label: 'Postcode', value: '', description: 'Postal code', required: false, required_status: 'optional' },
  { key: 'website', token: '{website}', label: 'Website', value: '', description: 'Canonical website link or booking URL', required: true, required_status: 'required' },
  { key: 'business_phone', token: '{business_phone}', label: 'Business phone', value: '', description: 'Primary contact phone number', required: false, required_status: 'optional' },
  { key: 'email', token: '{email}', label: 'Email', value: '', description: 'Business contact email address', required: false, required_status: 'optional' },
  { key: 'booking_arrival_notes', token: '{booking_arrival_notes}', label: 'Booking arrival notes', value: '', description: 'Special instructions upon customer arrival', required: false, required_status: 'optional' },
  { key: 'booking_url', token: '{booking_url}', label: 'Booking URL', value: '', description: 'Direct link to online booking page', required: false, required_status: 'optional' },
  { key: 'service_addons', token: '{service_addons}', label: 'Service add-ons', value: '', description: 'Current add-ons from Services settings (system-managed)', required: false, required_status: 'optional', readOnly: true },
];

const retryOnce = async <T,>(operation: () => Promise<T>): Promise<T> => {
  try {
    return await operation();
  } catch (firstError) {
    console.warn('Settings request failed, retrying once:', firstError);
    await new Promise((resolve) => window.setTimeout(resolve, 600));
    return operation();
  }
};


export default function SettingsView() {
  // Daily Agent Note (Temporary Context) state
  const [dailyNoteText, setDailyNoteText] = useState('');
  const [dailyNoteExpiresPreset, setDailyNoteExpiresPreset] = useState<DailyAgentNoteExpiryPreset>('end_of_today');
  const [dailyNoteExpiresAt, setDailyNoteExpiresAt] = useState<string | null>(null);
  const [dailyNoteUpdatedAt, setDailyNoteUpdatedAt] = useState<string | null>(null);
  const [dailyNoteActive, setDailyNoteActive] = useState(false);
  const [savingDailyNote, setSavingDailyNote] = useState(false);

  // Settings Form State
  const [apiKey, setApiKey] = useState('');
  const [systemPrompt, setSystemPrompt] = useState('');
  const [userPrompt, setUserPrompt] = useState('');
  const [hasGoogleCreds, setHasGoogleCreds] = useState(false);
  const [showMessageAvatars, setShowMessageAvatars] = useState(true);
  const [publicWebpageEnabled, setPublicWebpageEnabled] = useState(true);
  const [savingPublicWebpage, setSavingPublicWebpage] = useState(false);
  const [savingMessageDisplay, setSavingMessageDisplay] = useState(false);
  const [exportingMessages, setExportingMessages] = useState(false);
  const [clearingPendingDrafts, setClearingPendingDrafts] = useState(false);
  const [clearingReviewTags, setClearingReviewTags] = useState(false);
  const [catchUpLookbackDays, setCatchUpLookbackDays] = useState(3);
  const [savingCatchUpWindow, setSavingCatchUpWindow] = useState(false);
  const [routineCodeDeploymentPreAuthorised, setRoutineCodeDeploymentPreAuthorised] = useState(false);
  const [savingReleasePreAuthorisation, setSavingReleasePreAuthorisation] = useState(false);
  const [incomingAlarmEnabled, setIncomingAlarmEnabledState] = useState(() => getIncomingAlarmSettings().enabled);
  const [incomingAlarmVolume, setIncomingAlarmVolumeState] = useState(() => getIncomingAlarmSettings().volume);
  const [testingIncomingAlarm, setTestingIncomingAlarm] = useState(false);
  const [businessVariables, setBusinessVariables] = useState<BusinessVariable[]>(DEFAULT_BUSINESS_VARIABLES);
  const [savingBusinessVariables, setSavingBusinessVariables] = useState(false);
  const [showVariableEditor, setShowVariableEditor] = useState(false);
  const [copiedVariableToken, setCopiedVariableToken] = useState<string | null>(null);
  const [settingsConnectionError, setSettingsConnectionError] = useState(false);

  // Lists & Loaders
  const [knowledgeFiles, setKnowledgeFiles] = useState<KnowledgeFile[]>([]);
  const [loadingSettings, setLoadingSettings] = useState(false);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);
  const [uploadingKnowledge, setUploadingKnowledge] = useState(false);
  const [uploadingCreds, setUploadingCreds] = useState(false);
  const [learningTopic, setLearningTopic] = useState('');
  const [learningGuidance, setLearningGuidance] = useState('');
  const [learningScope] = useState<'shared'>('shared');
  const [savingLearning, setSavingLearning] = useState(false);
  const [redraftingPendingLearnings, setRedraftingPendingLearnings] = useState(false);
  const [lastSavedLearning, setLastSavedLearning] = useState<ManualLearningEntry | null>(null);
  const [learnedEntries, setLearnedEntries] = useState<LearnedInformationEntry[]>([]);
  const [editingLearnedId, setEditingLearnedId] = useState<string | null>(null);
  const [selectedLearnedIds, setSelectedLearnedIds] = useState<Set<string>>(new Set());
  const [approvingPendingLearnings, setApprovingPendingLearnings] = useState(false);
  const [generatingSmsLearningPreview, setGeneratingSmsLearningPreview] = useState(false);
  const [importingSmsLearningCandidates, setImportingSmsLearningCandidates] = useState(false);
  const [smsLearningPreview, setSmsLearningPreview] = useState<SmsLearningPreview | null>(null);
  const [knowledgeCurator, setKnowledgeCurator] = useState<KnowledgeCuratorState>({ runs: [], proposals: [] });
  const [runningKnowledgeAudit, setRunningKnowledgeAudit] = useState(false);
  const [updatingCuratorProposalId, setUpdatingCuratorProposalId] = useState<string | null>(null);

  // Modal states for File Editor & Moderation
  const [activeEditFile, setActiveEditFile] = useState<string | null>(null);
  const [activeEditFileSize, setActiveEditFileSize] = useState<number>(0);
  const [editorContent, setEditorContent] = useState('');
  const [modalTab, setModalTab] = useState<'editor' | 'moderator'>('editor');
  const [loadingFileContent, setLoadingFileContent] = useState(false);
  const [savingFileContent, setSavingFileContent] = useState(false);
  
  // Moderation state
  const [modQuery, setModQuery] = useState('');
  const [modResults, setModResults] = useState<SearchResultItem[]>([]);
  const [searchingMod, setSearchingMod] = useState(false);
  const [totalMatches, setTotalMatches] = useState(0);

  // Services & SMS Template states
  const [services, setServices] = useState<Service[]>([]);
  const [serviceAddons, setServiceAddons] = useState<ServiceAddon[]>([]);
  const [draggedIndex, setDraggedIndex] = useState<number | null>(null);
  const [smsTemplate, setSmsTemplate] = useState('');
  const [bookingReminder, setBookingReminder] = useState<BookingReminderConfig>({
    enabled: true,
    minutesBefore: 60,
    template: 'Hi {name}, just a reminder that your booking for {service} is at {time}. See you then. - {provider}',
  });
  const [savingBookingReminder, setSavingBookingReminder] = useState(false);
  const [availabilityConfig, setAvailabilityConfig] = useState<AvailabilityConfig | null>(null);
  const [minBookingNoticeMinutes, setMinBookingNoticeMinutes] = useState<number>(30);
  const [minBookingNoticeInput, setMinBookingNoticeInput] = useState<string>('30');
  const [savingMinBookingNotice, setSavingMinBookingNotice] = useState(false);
  const [savingServices, setSavingServices] = useState(false);
  const [savingSmsTemplate, setSavingSmsTemplate] = useState(false);


  // New service form state
  const [newServiceName, setNewServiceName] = useState('');
  const [newServiceDesc, setNewServiceDesc] = useState('');
  const [newServicePrice, setNewServicePrice] = useState(100);
  const [newServiceDuration, setNewServiceDuration] = useState(60);
  const [newServiceBufferMinutes, setNewServiceBufferMinutes] = useState(0);
  const [newServiceShowDuration, setNewServiceShowDuration] = useState(true);
  const [newServiceAddonIds, setNewServiceAddonIds] = useState<string[]>([]);

  // New add-on form state. Extra time is optional and defaults to zero.
  const [newAddonName, setNewAddonName] = useState('');
  const [newAddonDescription, setNewAddonDescription] = useState('');
  const [newAddonPrice, setNewAddonPrice] = useState(0);
  const [newAddonExtraTime, setNewAddonExtraTime] = useState(0);
  const [newAddonServiceIds, setNewAddonServiceIds] = useState<string[]>([]);

  // Edit service form state
  const [editingServiceId, setEditingServiceId] = useState<string | null>(null);
  const [editServiceName, setEditServiceName] = useState('');
  const [editServiceDesc, setEditServiceDesc] = useState('');
  const [editServicePrice, setEditServicePrice] = useState(100);
  const [editServiceDuration, setEditServiceDuration] = useState(60);
  const [editServiceBufferMinutes, setEditServiceBufferMinutes] = useState(0);
  const [editServiceShowDuration, setEditServiceShowDuration] = useState(true);
  const [editServiceAddonIds, setEditServiceAddonIds] = useState<string[]>([]);


  // Working hours state
  const [workingHours, setWorkingHours] = useState<WorkingHourEntry[]>([]);
  const [savingWorkingHours, setSavingWorkingHours] = useState(false);

  // Unified SMS Transport (Android SMS Gateway + MobileMessage) state
  const [outboundProvider, setOutboundProvider] = useState<'android_gateway' | 'mobilemessage'>('android_gateway');
  const [androidGatewayEnabled, setAndroidGatewayEnabled] = useState(true);
  const [androidGatewayUrl, setAndroidGatewayUrl] = useState('');
  const [androidGatewayUsername, setAndroidGatewayUsername] = useState('');
  const [androidGatewayPassword, setAndroidGatewayPassword] = useState('');
  const [hasAndroidGatewayPassword, setHasAndroidGatewayPassword] = useState(false);
  const [androidGatewaySimNumber, setAndroidGatewaySimNumber] = useState('');
  const [androidGatewayWebhookSecret, setAndroidGatewayWebhookSecret] = useState('');
  const [hasAndroidGatewayWebhookSecret, setHasAndroidGatewayWebhookSecret] = useState(false);
  const [mobilemessageEnabled, setMobilemessageEnabled] = useState(true);
  const [mmUsername, setMmUsername] = useState('');
  const [mmPassword, setMmPassword] = useState('');
  const [mmHasPassword, setMmHasPassword] = useState(false);
  const [mmSender, setMmSender] = useState('');
  const [savingMmConfig, setSavingMmConfig] = useState(false);
  const [copiedWebhook, setCopiedWebhook] = useState(false);
  const [copiedAndroidWebhook, setCopiedAndroidWebhook] = useState(false);

  // User App, Arrival Window & Voice Calling state
  const [userEnabled, setUserEnabled] = useState(false);
  const [userUsername, setUserUsername] = useState('user');
  const [userPassword, setUserPassword] = useState('');
  const [hasUserPassword, setHasUserPassword] = useState(false);
  const [arrivalWindowBeforeMinutes, setArrivalWindowBeforeMinutes] = useState(30);
  const [arrivalWindowAfterMinutes, setArrivalWindowAfterMinutes] = useState(30);
  const [clientManageCutoffMinutes, setClientManageCutoffMinutes] = useState(0);
  const [voiceCallEnabled, setVoiceCallEnabled] = useState(true);
  const [arrivalChatEnabled, setArrivalChatEnabled] = useState(true);
  const [newBookingChimeCount, setNewBookingChimeCount] = useState(2);
  const [notifyOnlyDuringScheduledHours, setNotifyOnlyDuringScheduledHours] = useState(true);
  const [audioNotifyBeforeShiftMinutes, setAudioNotifyBeforeShiftMinutes] = useState(30);
  const [muteAudioDuringActiveBooking, setMuteAudioDuringActiveBooking] = useState(true);

  // Notification Test & Verification Panel state
  const [testNotifSelected, setTestNotifSelected] = useState<{
    new_booking: boolean;
    customer_arrival: boolean;
    booking_end_warning: boolean;
  }>({
    new_booking: true,
    customer_arrival: false,
    booking_end_warning: false,
  });
  const [testNotifSimulateInBooking, setTestNotifSimulateInBooking] = useState(false);
  const [testNotifBypassQuietRules, setTestNotifBypassQuietRules] = useState(true);
  const [testNotifRuns, setTestNotifRuns] = useState<UserNotificationTestRunItem[]>([]);
  const [testNotifActiveConnections, setTestNotifActiveConnections] = useState(0);
  const [testNotifUserOnline, setTestNotifUserOnline] = useState(false);
  const [testNotifTriggering, setTestNotifTriggering] = useState(false);
  const [testNotifGuidedStarting, setTestNotifGuidedStarting] = useState(false);
  const [testNotifSilencing, setTestNotifSilencing] = useState(false);
  const [testNotifPollingActive, setTestNotifPollingActive] = useState(false);
  const [testNotifFeedback, setTestNotifFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const testNotifPollUntilRef = useRef<number>(0);
  const [arrivalTriggerSmsNumbersText, setArrivalTriggerSmsNumbersText] = useState('');
  const [arrivalTriggerSmsKeywordsText, setArrivalTriggerSmsKeywordsText] = useState('');
  const [webrtcStunUrlsText, setWebrtcStunUrlsText] = useState('stun:stun.l.google.com:19302\nstun:stun.cloudflare.com:3478');
  const [webrtcTurnUrlsText, setWebrtcTurnUrlsText] = useState('');
  const [webrtcTurnUsername, setWebrtcTurnUsername] = useState('');
  const [webrtcTurnCredential, setWebrtcTurnCredential] = useState('');
  const [hasTurnCredential, setHasTurnCredential] = useState(false);
  const [webrtcForceRelay, setWebrtcForceRelay] = useState(false);
  const [arrivalAddress, setArrivalAddress] = useState('');
  const [arrivalParkingInstructions, setArrivalParkingInstructions] = useState('');
  const [arrivalGoogleMapsUrl, setArrivalGoogleMapsUrl] = useState('');
  const [arrivalWelcomeMessage, setArrivalWelcomeMessage] = useState(DEFAULT_ARRIVAL_WELCOME_MESSAGE);
  const [voiceTriggerEnabled, setVoiceTriggerEnabled] = useState(false);
  const [voiceTriggerPhrase, setVoiceTriggerPhrase] = useState(DEFAULT_VOICE_TRIGGER_PHRASE);
  const [voiceTriggerMessage1, setVoiceTriggerMessage1] = useState(DEFAULT_VOICE_TRIGGER_MESSAGE_1);
  const [voiceTriggerMessage2, setVoiceTriggerMessage2] = useState(DEFAULT_VOICE_TRIGGER_MESSAGE_2);
  const [appointmentWorkflowEnabled, setAppointmentWorkflowEnabled] = useState(false);
  const [userAssistantAiEnabled, setUserAssistantAiEnabled] = useState(true);
  const [appointmentGraceMinutes, setAppointmentGraceMinutes] = useState(5);
  const [appointmentFollowupIntervalMinutes, setAppointmentFollowupIntervalMinutes] = useState(10);
  const [appointmentMaxFollowups, setAppointmentMaxFollowups] = useState(2);
  const [appointmentNoShowThresholdMinutes, setAppointmentNoShowThresholdMinutes] = useState(25);
  const [appointmentIgnoreBufferOnLateReschedule, setAppointmentIgnoreBufferOnLateReschedule] = useState(true);
  const [appointmentAutoRescheduleEnabled, setAppointmentAutoRescheduleEnabled] = useState(true);
  const [appointmentEscalateOnConflict, setAppointmentEscalateOnConflict] = useState(true);
  const [runningAssistantSimulation, setRunningAssistantSimulation] = useState(false);
  const [assistantSimulationResult, setAssistantSimulationResult] = useState<AssistantSimulationResponse | null>(null);
  const [assistantSimulationError, setAssistantSimulationError] = useState<string | null>(null);
  const [expandedSimScenarios, setExpandedSimScenarios] = useState<Record<string, boolean>>({});
  const [userOnline, setUserOnline] = useState(false);
  const [activeUserConnections, setActiveUserConnections] = useState(0);
  const [lastUserLoginAt, setLastUserLoginAt] = useState<string | null>(null);
  const [lastUserLoginDevice, setLastUserLoginDevice] = useState<string | null>(null);
  const [userLoginHistory, setUserLoginHistory] = useState<UserLoginHistoryItem[]>([]);
  const [refreshingUserStatus, setRefreshingUserStatus] = useState(false);
  const [userDiagnostics, setUserDiagnostics] = useState<UserAppDiagnosticItem[]>([]);
  const [userDiagnosticsTotal, setUserDiagnosticsTotal] = useState(0);
  const [userDiagnosticsCategory, setUserDiagnosticsCategory] = useState<UserAppDiagnosticCategory>('all');
  const [userDiagnosticsLoading, setUserDiagnosticsLoading] = useState(false);
  const [userDiagnosticsError, setUserDiagnosticsError] = useState<string | null>(null);
  const [expandedDiagnosticIds, setExpandedDiagnosticIds] = useState<Record<string, boolean>>({});
  const [savingUserApp, setSavingUserApp] = useState(false);
  const [copiedEmbed, setCopiedEmbed] = useState(false);
  const [copiedIframe, setCopiedIframe] = useState(false);

  // Q&A Rules state
  const [qaRules, setQaRules] = useState<QARule[]>([]);
  const [newRuleTrigger, setNewRuleTrigger] = useState('');
  const [newRuleReply, setNewRuleReply] = useState('');
  const [savingQaRules, setSavingQaRules] = useState(false);

  // First-contact auto-responder state
  const [firstContactConfig, setFirstContactConfig] = useState<FirstContactAutoresponderSettings>({
    accounts: {
      primary: { enabled: false, cooldownDays: 30, delaySeconds: 0, message: '' },
    },
    labels: { primary: 'SMS' }
  });
  const [savingFirstContact, setSavingFirstContact] = useState(false);
  const [blockedContacts, setBlockedContacts] = useState<BlockedContact[]>([]);
  const [unblockingContactId, setUnblockingContactId] = useState<string | null>(null);
  const [bulkSmsRecipients, setBulkSmsRecipients] = useState('');
  const [bulkSmsMessage, setBulkSmsMessage] = useState('');
  const [bulkSmsRatePerMinute, setBulkSmsRatePerMinute] = useState(6);
  const [bulkSmsScheduledStartAt, setBulkSmsScheduledStartAt] = useState('');
  const [bulkSmsWindowStart, setBulkSmsWindowStart] = useState('');
  const [bulkSmsWindowEnd, setBulkSmsWindowEnd] = useState('');
  const [bulkSmsIncludeOptOutFooter, setBulkSmsIncludeOptOutFooter] = useState(true);
  const [bulkSmsHideFromThread, setBulkSmsHideFromThread] = useState(true);
  const [sendingBulkSms, setSendingBulkSms] = useState(false);
  const [bulkSmsResult, setBulkSmsResult] = useState<BulkSmsResult | null>(null);
  const [bulkSmsRequestId, setBulkSmsRequestId] = useState<string | null>(null);
  const [bulkSmsCampaigns, setBulkSmsCampaigns] = useState<BulkSmsCampaign[]>([]);
  const [loadingBulkSmsCampaigns, setLoadingBulkSmsCampaigns] = useState(false);
  const [campaignActionId, setCampaignActionId] = useState<string | null>(null);
  const [expandedFailedCampaignIds, setExpandedFailedCampaignIds] = useState<Record<string, boolean>>({});
  const [failedRecipientsByCampaign, setFailedRecipientsByCampaign] = useState<Record<string, BulkSmsCampaignRecipient[]>>({});
  const [loadingFailedCampaignIds, setLoadingFailedCampaignIds] = useState<Record<string, boolean>>({});
  const [bulkSmsOptOuts, setBulkSmsOptOuts] = useState<BulkSmsOptOutItem[]>([]);
  const [loadingBulkSmsOptOuts, setLoadingBulkSmsOptOuts] = useState(false);
  const [newOptOutPhone, setNewOptOutPhone] = useState('');
  const [newOptOutReason, setNewOptOutReason] = useState('');
  const [addingOptOut, setAddingOptOut] = useState(false);
  const [removingOptOutPhone, setRemovingOptOutPhone] = useState<string | null>(null);
  const [audienceStartDate, setAudienceStartDate] = useState('');
  const [audienceEndDate, setAudienceEndDate] = useState('');
  const [audienceSortOrder, setAudienceSortOrder] = useState<'desc' | 'asc'>('desc');
  const [audienceIncludeKeywords, setAudienceIncludeKeywords] = useState('');
  const [audienceExcludeKeywords, setAudienceExcludeKeywords] = useState('');
  const [previewingAudience, setPreviewingAudience] = useState(false);
  const [audiencePreview, setAudiencePreview] = useState<BulkSmsAudiencePreview | null>(null);
  const [audienceRecipients, setAudienceRecipients] = useState<BulkSmsAudienceRecipient[]>([]);

  // Provider avatar state
  const [providerAvatarUrl, setProviderAvatarUrl] = useState<string>('/api/public/provider-avatar');
  const [hasCustomProviderAvatar, setHasCustomProviderAvatar] = useState(false);
  const [providerAvatarLoadFailed, setProviderAvatarLoadFailed] = useState(false);
  const [uploadingProviderAvatar, setUploadingProviderAvatar] = useState(false);
  const [deletingProviderAvatar, setDeletingProviderAvatar] = useState(false);
  const providerAvatarInputRef = useRef<HTMLInputElement | null>(null);

  // Parking image state
  const [parkingImageUrl, setParkingImageUrl] = useState<string>('');
  const [hasParkingImage, setHasParkingImage] = useState(false);
  const [parkingImageLoadFailed, setParkingImageLoadFailed] = useState(false);
  const [uploadingParkingImage, setUploadingParkingImage] = useState(false);
  const [deletingParkingImage, setDeletingParkingImage] = useState(false);

  // AI Photos (for MMS) state
  const [aiPhotos, setAiPhotos] = useState<AiPhotoItem[]>([]);
  const [aiPhotoLabel, setAiPhotoLabel] = useState('');
  const [aiPhotoDraftLabels, setAiPhotoDraftLabels] = useState<Record<string, string>>({});
  const [uploadingAiPhotos, setUploadingAiPhotos] = useState(false);
  const [updatingAiPhotoId, setUpdatingAiPhotoId] = useState<string | null>(null);
  const [deletingAiPhotoId, setDeletingAiPhotoId] = useState<string | null>(null);
  const aiPhotoInputRef = useRef<HTMLInputElement | null>(null);

  // Landing Page Photos & Videos state
  const [landingMedia, setLandingMedia] = useState<LandingMediaItem[]>([]);
  const [landingMediaLoadError, setLandingMediaLoadError] = useState<string | null>(null);
  const [uploadingLandingSlotId, setUploadingLandingSlotId] = useState<string | null>(null);
  const [deletingLandingSlotId, setDeletingLandingSlotId] = useState<string | null>(null);
  const [landingMediaErrors, setLandingMediaErrors] = useState<Record<string, string>>({});
  const landingMediaInputRefs = useRef<Record<string, HTMLInputElement | null>>({});

  useEffect(() => {
    setAiPhotoDraftLabels(prev => {
      const next: Record<string, string> = {};
      for (const photo of aiPhotos) {
        next[photo.id] = prev[photo.id] !== undefined ? prev[photo.id] : (photo.label ?? '');
      }
      return next;
    });
  }, [aiPhotos]);

  // Banners
  const [banner, setBanner] = useState<{ type: 'success' | 'error'; message: string } | null>(null);

  const triggerBanner = (type: 'success' | 'error', message: string) => {
    setBanner({ type, message });
    setTimeout(() => setBanner(null), 5000);
  };

  const handleProviderAvatarUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setUploadingProviderAvatar(true);
    try {
      const result = await uploadProviderAvatar(file);
      setProviderAvatarUrl(result.providerAvatarUrl || '/api/public/provider-avatar');
      setHasCustomProviderAvatar(Boolean(result.hasCustomProviderAvatar));
      setProviderAvatarLoadFailed(false);
      triggerBanner('success', 'Provider photo updated.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to upload provider photo.');
    } finally {
      setUploadingProviderAvatar(false);
      event.target.value = '';
    }
  };

  const handleProviderAvatarReset = async () => {
    setDeletingProviderAvatar(true);
    try {
      const result = await deleteProviderAvatar();
      setProviderAvatarUrl(result.providerAvatarUrl || '/api/public/provider-avatar');
      setHasCustomProviderAvatar(Boolean(result.hasCustomProviderAvatar));
      setProviderAvatarLoadFailed(false);
      triggerBanner('success', 'Provider photo reset to default.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to reset provider photo.');
    } finally {
      setDeletingProviderAvatar(false);
    }
  };

  const handleParkingImageUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setUploadingParkingImage(true);
    try {
      const bytes = await file.arrayBuffer();
      const safeName = file.name?.trim() ? file.name : 'upload.jpg';
      const materializedFile = new globalThis.File([bytes], safeName, { type: file.type || 'image/jpeg' });
      const result = await uploadParkingImage(materializedFile);
      setParkingImageUrl(result.parkingImageUrl || '');
      setHasParkingImage(Boolean(result.hasParkingImage));
      setParkingImageLoadFailed(false);
      triggerBanner('success', 'Parking image updated.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to upload parking image.');
    } finally {
      setUploadingParkingImage(false);
      event.target.value = '';
    }
  };

  const handleParkingImageDelete = async () => {
    setDeletingParkingImage(true);
    try {
      const result = await deleteParkingImage();
      setParkingImageUrl(result.parkingImageUrl || '');
      setHasParkingImage(Boolean(result.hasParkingImage));
      setParkingImageLoadFailed(false);
      triggerBanner('success', 'Parking image removed.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to remove parking image.');
    } finally {
      setDeletingParkingImage(false);
    }
  };

  const handleAiPhotosUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    if (files.length === 0) return;
    setUploadingAiPhotos(true);
    try {
      const uploaded: AiPhotoItem[] = [];
      for (const file of files) {
        const item = await uploadAiPhoto(file, aiPhotoLabel);
        uploaded.push(item);
      }
      setAiPhotos(prev => [...uploaded.reverse(), ...prev]);
      setAiPhotoLabel('');
      triggerBanner('success', uploaded.length === 1 ? 'AI photo uploaded.' : `${uploaded.length} AI photos uploaded.`);
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to upload AI photo.');
    } finally {
      setUploadingAiPhotos(false);
      event.target.value = '';
    }
  };

  const handleSaveAiPhotoLabel = async (photo: AiPhotoItem) => {
    if (updatingAiPhotoId) return;
    const nextLabel = (aiPhotoDraftLabels[photo.id] ?? photo.label ?? '').trim();
    setUpdatingAiPhotoId(photo.id);
    try {
      const updated = await updateAiPhoto(photo.id, { label: nextLabel });
      setAiPhotos(prev => prev.map(item => (item.id === photo.id ? updated : item)));
      setAiPhotoDraftLabels(prev => ({ ...prev, [photo.id]: updated.label ?? nextLabel }));
      triggerBanner('success', 'AI photo description updated.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to update AI photo description.');
    } finally {
      setUpdatingAiPhotoId(null);
    }
  };

  const handleToggleAiPhotoOkToShare = async (photo: AiPhotoItem, okToShare: boolean) => {
    if (updatingAiPhotoId) return;
    setUpdatingAiPhotoId(photo.id);
    try {
      const updated = await updateAiPhoto(photo.id, { okToShare });
      setAiPhotos(prev => prev.map(item => (item.id === photo.id ? updated : item)));
      triggerBanner('success', updated.okToShare !== false ? 'Photo marked OK to share.' : 'Photo set to library only.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to update AI photo sharing setting.');
    } finally {
      setUpdatingAiPhotoId(null);
    }
  };

  const handleDeleteAiPhoto = async (photoId: string) => {
    if (deletingAiPhotoId) return;
    setDeletingAiPhotoId(photoId);
    try {
      await deleteAiPhoto(photoId);
      setAiPhotos(prev => prev.filter(photo => photo.id !== photoId));
      triggerBanner('success', 'AI photo deleted.');
    } catch (err) {
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to delete AI photo.');
    } finally {
      setDeletingAiPhotoId(null);
    }
  };

  const handleLandingMediaUpload = async (item: LandingMediaItem, event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setUploadingLandingSlotId(item.slotId);
    setLandingMediaErrors(prev => {
      const next = { ...prev };
      delete next[item.slotId];
      return next;
    });
    try {
      const updated = await uploadLandingMedia(item.slotId, file);
      setLandingMedia(prev => prev.map(entry => (entry.slotId === item.slotId ? updated : entry)));
      triggerBanner('success', `${item.label} updated.`);
    } catch (err) {
      const message = err instanceof Error ? err.message : `Failed to upload ${item.label}.`;
      setLandingMediaErrors(prev => ({ ...prev, [item.slotId]: message }));
      triggerBanner('error', message);
    } finally {
      setUploadingLandingSlotId(null);
      event.target.value = '';
    }
  };

  const handleLandingMediaReset = async (item: LandingMediaItem) => {
    if (deletingLandingSlotId) return;
    setDeletingLandingSlotId(item.slotId);
    setLandingMediaErrors(prev => {
      const next = { ...prev };
      delete next[item.slotId];
      return next;
    });
    try {
      const updated = await deleteLandingMedia(item.slotId);
      setLandingMedia(prev => prev.map(entry => (entry.slotId === item.slotId ? updated : entry)));
      triggerBanner('success', `${item.label} reset to default.`);
    } catch (err) {
      const message = err instanceof Error ? err.message : `Failed to reset ${item.label}.`;
      setLandingMediaErrors(prev => ({ ...prev, [item.slotId]: message }));
      triggerBanner('error', message);
    } finally {
      setDeletingLandingSlotId(null);
    }
  };

  // Fetch initial data — load independently so one failure doesn't blank everything
  const loadAllSettings = useCallback(async () => {
    setLoadingSettings(true);
    try {
      const settingsData = await retryOnce(getSettings);
      setApiKey(settingsData.openaiApiKey);
      setSystemPrompt(settingsData.systemPrompt);
      setUserPrompt(settingsData.userPrompt);
      setHasGoogleCreds(settingsData.hasGoogleCredentials);
      setShowMessageAvatars(settingsData.showMessageAvatars !== false);
      setCatchUpLookbackDays(settingsData.catchUpLookbackDays ?? 3);
      setRoutineCodeDeploymentPreAuthorised(settingsData.routineCodeDeploymentPreAuthorised === true);
      setPublicWebpageEnabled(settingsData.publicWebpageEnabled !== false);
      setProviderAvatarUrl(settingsData.providerAvatarUrl || '/api/public/provider-avatar');
      setHasCustomProviderAvatar(Boolean(settingsData.hasCustomProviderAvatar));
      setProviderAvatarLoadFailed(false);
      setSettingsConnectionError(false);

    } catch (err) {
      console.error('settings fetch failed:', err);
      setSettingsConnectionError(true);
      triggerBanner('error', 'Failed to load system settings from backend.');
    } finally {
      setLoadingSettings(false);
    }
    try { setServices(await retryOnce(getServices)); } catch (e) { console.error('services fetch failed:', e); }
    try { setServiceAddons(await retryOnce(getServiceAddons)); } catch (e) { console.error('service add-ons fetch failed:', e); }
    try { setBusinessVariables(await retryOnce(getBusinessVariables)); } catch (e) { console.error('business variables fetch failed:', e); }
    try {
      const loadedPhotos = await retryOnce(getAiPhotos);
      setAiPhotos(loadedPhotos);
      setAiPhotoDraftLabels(Object.fromEntries(loadedPhotos.map(photo => [photo.id, photo.label ?? ''])));
    } catch (e) { console.error('AI photos fetch failed:', e); }
    try {
      const loadedLandingMedia = await retryOnce(getLandingMedia);
      setLandingMedia(loadedLandingMedia);
      setLandingMediaLoadError(null);
    } catch (e) {
      console.error('landing media fetch failed:', e);
      setLandingMediaLoadError(e instanceof Error ? e.message : 'Failed to load landing page media.');
    }
    try { setSmsTemplate((await retryOnce(getSmsTemplate)).template); } catch (e) { console.error('sms template fetch failed:', e); }
    try { setBookingReminder(await retryOnce(getBookingReminderConfig)); } catch (e) { console.error('booking reminder settings fetch failed:', e); }
    try {
      const avail = await retryOnce(getAvailabilityConfig);
      setAvailabilityConfig(avail);
      const notice = typeof avail.minBookingNoticeMinutes === 'number' && Number.isFinite(avail.minBookingNoticeMinutes)
        ? Math.max(0, Math.min(10080, Math.round(avail.minBookingNoticeMinutes)))
        : 30;
      setMinBookingNoticeMinutes(notice);
      setMinBookingNoticeInput(String(notice));
    } catch (e) { console.error('availability settings fetch failed:', e); }
    try { setWorkingHours(await retryOnce(getWorkingHours)); } catch (e) { console.error('working hours fetch failed:', e); }
    try {
      const mm = await retryOnce(getMobileMessageConfig);
      setOutboundProvider(mm.outboundProvider === 'mobilemessage' ? 'mobilemessage' : 'android_gateway');
      setAndroidGatewayEnabled(mm.androidGatewayEnabled !== false);
      setAndroidGatewayUrl(mm.androidGatewayUrl || '');
      setAndroidGatewayUsername(mm.androidGatewayUsername || '');
      setAndroidGatewayPassword('');
      setHasAndroidGatewayPassword(Boolean(mm.hasAndroidGatewayPassword));
      setAndroidGatewaySimNumber(mm.androidGatewaySimNumber ? String(mm.androidGatewaySimNumber) : '');
      setAndroidGatewayWebhookSecret('');
      setHasAndroidGatewayWebhookSecret(Boolean(mm.hasAndroidGatewayWebhookSecret));
      setMobilemessageEnabled(mm.mobilemessageEnabled ?? Boolean(mm.enabled));
      setMmUsername(mm.username || '');
      setMmPassword('');
      setMmHasPassword(Boolean(mm.hasPassword));
      setMmSender(mm.sender || '');
    } catch (e) { console.error('SMS gateway settings fetch failed:', e); }
    try {
      const emp = await retryOnce(getUserAppSettings);
      setUserEnabled(Boolean(emp.userEnabled));
      setUserUsername(emp.userUsername || 'user');
      setUserPassword('');
      setHasUserPassword(Boolean(emp.hasUserPassword));
      setArrivalWindowBeforeMinutes(Number(emp.arrivalWindowBeforeMinutes ?? 30));
      setArrivalWindowAfterMinutes(Number(emp.arrivalWindowAfterMinutes ?? 30));
      setClientManageCutoffMinutes(Number(emp.clientManageCutoffMinutes ?? 0));
      setVoiceCallEnabled(emp.voiceCallEnabled !== false);
      setArrivalChatEnabled(emp.arrivalChatEnabled !== false);
      setNewBookingChimeCount(Number(emp.newBookingChimeCount ?? 2));
      setNotifyOnlyDuringScheduledHours(emp.notifyOnlyDuringScheduledHours !== false);
      setAudioNotifyBeforeShiftMinutes(Number(emp.audioNotifyBeforeShiftMinutes ?? 30));
      setMuteAudioDuringActiveBooking(emp.muteAudioDuringActiveBooking !== false);
      try {
        const testStatus = await getAdminTestNotificationsStatus();
        setTestNotifActiveConnections(Number(testStatus.activeUserConnections ?? 0));
        setTestNotifUserOnline(Boolean(testStatus.userOnline));
        setTestNotifRuns(Array.isArray(testStatus.runs) ? testStatus.runs : []);
      } catch (statusErr) {
        console.error('Notification test status fetch failed:', statusErr);
      }
      try {
        const diagRes = await getAdminUserDiagnostics(100, userDiagnosticsCategory);
        setUserDiagnostics(diagRes.items);
        setUserDiagnosticsTotal(diagRes.total);
        setUserDiagnosticsError(null);
      } catch (diagErr) {
        console.error('User diagnostics fetch failed:', diagErr);
        setUserDiagnosticsError(diagErr instanceof Error ? diagErr.message : 'Failed to load diagnostics.');
      }
      setArrivalTriggerSmsNumbersText((emp.arrivalTriggerSmsNumbers || []).join('\n'));
      setArrivalTriggerSmsKeywordsText((emp.arrivalTriggerSmsKeywords || []).join('\n'));
      setWebrtcStunUrlsText((emp.webrtcStunUrls || []).join('\n'));
      setWebrtcTurnUrlsText((emp.webrtcTurnUrls || []).join('\n'));
      setWebrtcTurnUsername(emp.webrtcTurnUsername || '');
      setWebrtcTurnCredential('');
      setHasTurnCredential(Boolean(emp.hasTurnCredential ?? emp.hasWebrtcTurnPassword));
      setWebrtcForceRelay(Boolean(emp.webrtcForceRelay));
      setArrivalAddress(emp.arrivalAddress || '');
      setArrivalParkingInstructions(emp.arrivalParkingInstructions || '');
      setArrivalGoogleMapsUrl(emp.arrivalGoogleMapsUrl || '');
      setArrivalWelcomeMessage(emp.arrivalWelcomeMessage ?? DEFAULT_ARRIVAL_WELCOME_MESSAGE);
      setVoiceTriggerEnabled(Boolean(emp.voiceTriggerEnabled));
      setVoiceTriggerPhrase(emp.voiceTriggerPhrase ?? DEFAULT_VOICE_TRIGGER_PHRASE);
      setVoiceTriggerMessage1(emp.voiceTriggerMessage1 ?? DEFAULT_VOICE_TRIGGER_MESSAGE_1);
      setVoiceTriggerMessage2(emp.voiceTriggerMessage2 ?? DEFAULT_VOICE_TRIGGER_MESSAGE_2);
      setAppointmentWorkflowEnabled(Boolean(emp.appointmentWorkflowEnabled));
      setUserAssistantAiEnabled(emp.userAssistantAiEnabled !== false);
      setAppointmentGraceMinutes(Number(emp.appointmentGraceMinutes ?? 5));
      setAppointmentFollowupIntervalMinutes(Number(emp.appointmentFollowupIntervalMinutes ?? 10));
      setAppointmentMaxFollowups(Number(emp.appointmentMaxFollowups ?? 2));
      setAppointmentNoShowThresholdMinutes(Number(emp.appointmentNoShowThresholdMinutes ?? 25));
      setAppointmentIgnoreBufferOnLateReschedule(emp.appointmentIgnoreBufferOnLateReschedule !== false);
      setAppointmentAutoRescheduleEnabled(emp.appointmentAutoRescheduleEnabled !== false);
      setAppointmentEscalateOnConflict(emp.appointmentEscalateOnConflict !== false);
      applyUserAppStatus(emp);
    } catch (e) { console.error('user app settings fetch failed:', e); }
    try {
      const parkingImg = await retryOnce(getParkingImageSettings);
      setParkingImageUrl(parkingImg.parkingImageUrl || '');
      setHasParkingImage(Boolean(parkingImg.hasParkingImage));
      setParkingImageLoadFailed(false);
    } catch (e) { console.error('parking image settings fetch failed:', e); }
    try { setQaRules(await retryOnce(getQARules)); } catch (e) { console.error('qa rules fetch failed:', e); }
    try { setFirstContactConfig(await retryOnce(getFirstContactAutoresponder)); } catch (e) { console.error('first-contact auto-responder fetch failed:', e); }
    try { setLearnedEntries(await retryOnce(listLearnedInformation)); } catch (e) { console.error('learned rules fetch failed:', e); }
    try { setKnowledgeCurator(await retryOnce(getKnowledgeCuratorState)); } catch (e) { console.error('knowledge curator fetch failed:', e); }
    try { setBlockedContacts(await retryOnce(listBlockedContacts)); } catch (e) { console.error('blocked contacts fetch failed:', e); }
    try {
      const dailyNote = await retryOnce(getDailyAgentNote);
      setDailyNoteText(dailyNote.note || '');
      setDailyNoteExpiresAt(dailyNote.expiresAt ?? null);
      setDailyNoteUpdatedAt(dailyNote.updatedAt ?? null);
      setDailyNoteActive(Boolean(dailyNote.active));
    } catch (e) {
      console.error('daily agent note fetch failed:', e);
      triggerBanner('error', e instanceof Error ? e.message : 'Failed to load daily agent note.');
    }
  }, []);

  useEffect(() => {
    if (!testNotifPollingActive) return;
    let cancelled = false;
    const poll = async () => {
      if (cancelled) return;
      try {
        const latest = await getAdminTestNotificationsStatus();
        if (cancelled) return;
        setTestNotifActiveConnections(Number(latest.activeUserConnections ?? 0));
        setTestNotifUserOnline(Boolean(latest.userOnline));
        setTestNotifRuns(Array.isArray(latest.runs) ? latest.runs : []);
      } catch (err) {
        console.error('Notification test status poll failed:', err);
      }
      if (!cancelled && Date.now() >= testNotifPollUntilRef.current) {
        setTestNotifPollingActive(false);
      }
    };
    const intervalId = window.setInterval(poll, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
  }, [testNotifPollingActive]);

  const fetchKnowledgeFilesList = useCallback(async () => {
    setLoadingFiles(true);
    try {
      const files = await retryOnce(listKnowledgeFiles);
      setKnowledgeFiles(files);
    } catch (error) {
      console.error(error);
      triggerBanner('error', 'Knowledge documents could not be loaded. Use Refresh to try again.');
    } finally {
      setLoadingFiles(false);
    }
  }, []);

  const loadBulkSmsCampaigns = useCallback(async (silent = false) => {
    if (!silent) setLoadingBulkSmsCampaigns(true);
    try {
      const data = await fetchBulkSmsCampaigns(50, 0);
      setBulkSmsCampaigns(data.campaigns);
    } catch (err) {
      console.error('Failed to load bulk SMS campaigns:', err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to load bulk SMS campaigns.');
    } finally {
      if (!silent) setLoadingBulkSmsCampaigns(false);
    }
  }, []);

  const loadBulkSmsOptOuts = useCallback(async () => {
    setLoadingBulkSmsOptOuts(true);
    try {
      const data = await fetchBulkSmsOptOuts('primary', 100, 0);
      setBulkSmsOptOuts(data.optOuts);
    } catch (err) {
      console.error('Failed to load bulk SMS opt-outs:', err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to load opted-out numbers.');
    } finally {
      setLoadingBulkSmsOptOuts(false);
    }
  }, []);

  useEffect(() => {
    loadAllSettings();
    fetchKnowledgeFilesList();
    void loadBulkSmsCampaigns();
    void loadBulkSmsOptOuts();
  }, [loadAllSettings, fetchKnowledgeFilesList, loadBulkSmsCampaigns, loadBulkSmsOptOuts]);

  const hasActiveBulkSmsCampaigns = bulkSmsCampaigns.some(
    (campaign) =>
      campaign.status === 'scheduled' ||
      campaign.status === 'running' ||
      campaign.status === 'waiting_window'
  );

  useEffect(() => {
    if (!hasActiveBulkSmsCampaigns) return;
    const timer = window.setInterval(() => {
      void loadBulkSmsCampaigns(true);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [hasActiveBulkSmsCampaigns, loadBulkSmsCampaigns]);

  const handleSaveDailyNote = async () => {
    if (savingDailyNote) return;
    setSavingDailyNote(true);
    try {
      const saved = await saveDailyAgentNote(dailyNoteText.trim(), dailyNoteExpiresPreset);
      setDailyNoteText(saved.note || '');
      setDailyNoteExpiresAt(saved.expiresAt ?? null);
      setDailyNoteUpdatedAt(saved.updatedAt ?? null);
      setDailyNoteActive(Boolean(saved.active));
      triggerBanner(
        'success',
        saved.active
          ? "Today's note for Tori saved and active."
          : "Today's note for Tori cleared."
      );
    } catch (err) {
      console.error('daily agent note save failed:', err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to save daily agent note.');
    } finally {
      setSavingDailyNote(false);
    }
  };

  const handleClearDailyNote = async () => {
    if (savingDailyNote) return;
    setSavingDailyNote(true);
    try {
      const saved = await saveDailyAgentNote('', 'never');
      setDailyNoteText(saved.note || '');
      setDailyNoteExpiresAt(saved.expiresAt ?? null);
      setDailyNoteUpdatedAt(saved.updatedAt ?? null);
      setDailyNoteActive(Boolean(saved.active));
      setDailyNoteExpiresPreset('end_of_today');
      triggerBanner('success', "Today's note for Tori cleared.");
    } catch (err) {
      console.error('daily agent note clear failed:', err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to clear daily agent note.');
    } finally {
      setSavingDailyNote(false);
    }
  };

  // Handle updates
  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingSettings(true);
    try {
      await updateSettings({
        openaiApiKey: apiKey.trim(),
        systemPrompt: systemPrompt.trim(),
        userPrompt: userPrompt.trim()
      });
      triggerBanner('success', 'Prompt configurations and API key updated successfully.');
      await loadAllSettings(); // Refresh settings to show obfuscated key
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to update settings configurations.');
    } finally {
      setSavingSettings(false);
    }
  };

  const handlePublicWebpageToggle = async () => {
    const nextValue = !publicWebpageEnabled;
    setPublicWebpageEnabled(nextValue);
    setSavingPublicWebpage(true);
    try {
      await updateSettings({ publicWebpageEnabled: nextValue });
      triggerBanner('success', `Public webpage ${nextValue ? 'enabled' : 'disabled'}.`);
    } catch (err) {
      console.error(err);
      setPublicWebpageEnabled(!nextValue);
      triggerBanner('error', 'Failed to update public webpage setting.');
    } finally {
      setSavingPublicWebpage(false);
    }
  };

  const handleMessageAvatarToggle = async () => {
    const nextValue = !showMessageAvatars;
    setShowMessageAvatars(nextValue);
    setSavingMessageDisplay(true);
    try {
      await updateSettings({ showMessageAvatars: nextValue });
      triggerBanner('success', `Message avatars ${nextValue ? 'enabled' : 'hidden'}.`);
    } catch (err) {
      console.error(err);
      setShowMessageAvatars(!nextValue);
      triggerBanner('error', 'Failed to update message avatar setting.');
    } finally {
      setSavingMessageDisplay(false);
    }
  };

  const handleClearPendingDrafts = async () => {
    const confirmed = window.confirm(
      'Remove every pending AI draft waiting for approval? This cannot be undone.'
    );
    if (!confirmed) return;

    setClearingPendingDrafts(true);
    try {
      const result = await clearPendingDrafts();
      triggerBanner(
        'success',
        result.removedDrafts === 0
          ? 'There were no pending AI drafts to remove.'
          : `Removed ${result.removedDrafts} pending AI draft${result.removedDrafts === 1 ? '' : 's'} from ${result.affectedThreads} conversation${result.affectedThreads === 1 ? '' : 's'}.`
      );
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to clear pending AI drafts.');
    } finally {
      setClearingPendingDrafts(false);
    }
  };

  const handleClearReviewTags = async () => {
    const confirmed = window.confirm(
      'Clear review tags that have no pending draft? This will not send messages or remove drafts.'
    );
    if (!confirmed) return;

    setClearingReviewTags(true);
    try {
      const result = await clearReviewOnlyThreads();
      triggerBanner(
        'success',
        result.clearedThreads === 0
          ? 'There were no review-only tags to clear.'
          : `Cleared ${result.clearedThreads} review tag${result.clearedThreads === 1 ? '' : 's'}. Pending drafts were left untouched.`
      );
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to clear review tags.');
    } finally {
      setClearingReviewTags(false);
    }
  };

  const handleSaveCatchUpWindow = async () => {
    if (!Number.isInteger(catchUpLookbackDays) || catchUpLookbackDays < 1 || catchUpLookbackDays > 30) {
      triggerBanner('error', 'Catch-up window must be a whole number from 1 to 30 days.');
      return;
    }
    const nextValue = catchUpLookbackDays;
    setCatchUpLookbackDays(nextValue);
    setSavingCatchUpWindow(true);
    try {
      await updateSettings({ catchUpLookbackDays: nextValue });
      triggerBanner('success', `Catch-up will only consider messages from the last ${nextValue} day${nextValue === 1 ? '' : 's'}.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save the catch-up window.');
    } finally {
      setSavingCatchUpWindow(false);
    }
  };

  const handleReleasePreAuthorisationToggle = async () => {
    const nextValue = !routineCodeDeploymentPreAuthorised;
    setRoutineCodeDeploymentPreAuthorised(nextValue);
    setSavingReleasePreAuthorisation(true);
    try {
      await updateSettings({ routineCodeDeploymentPreAuthorised: nextValue });
      triggerBanner('success', `Routine code deployment pre-authorisation ${nextValue ? 'enabled' : 'disabled'}.`);
    } catch (err) {
      console.error(err);
      setRoutineCodeDeploymentPreAuthorised(!nextValue);
      triggerBanner('error', 'Failed to update release pre-authorisation.');
    } finally {
      setSavingReleasePreAuthorisation(false);
    }
  };

  const handleIncomingAlarmToggle = async () => {
    const nextValue = !incomingAlarmEnabled;
    if (nextValue) {
      try {
        await unlockIncomingAlarmAudio();
      } catch (error) {
        console.error(error);
        triggerBanner('error', 'This browser could not enable audio. Check its sound permissions.');
        return;
      }
    } else {
      stopIncomingAlarm();
      setTestingIncomingAlarm(false);
    }
    setIncomingAlarmEnabled(nextValue);
    setIncomingAlarmEnabledState(nextValue);
    triggerBanner('success', `Customer arrival siren ${nextValue ? 'enabled' : 'disabled'} on this device.`);
  };

  const handleIncomingAlarmVolume = (volume: number) => {
    setIncomingAlarmVolume(volume);
    setIncomingAlarmVolumeState(volume);
  };

  const handleTestIncomingAlarm = async () => {
    if (testingIncomingAlarm) {
      stopIncomingAlarm();
      setTestingIncomingAlarm(false);
      return;
    }
    try {
      await unlockIncomingAlarmAudio();
      await playAirRaidSiren(incomingAlarmVolume, 4500);
      setTestingIncomingAlarm(true);
      window.setTimeout(() => setTestingIncomingAlarm(false), 4700);
    } catch (error) {
      console.error(error);
      triggerBanner('error', 'The test sound was blocked. Check this browser tab\'s sound permission.');
    }
  };

  const updateBusinessVariable = (index: number, field: keyof BusinessVariable, value: string) => {
    setBusinessVariables((current) => current.map((item, itemIndex) => {
      if (itemIndex !== index) return item;
      if (item.readOnly) return item;
      const nextValue = field === 'key'
        ? value.toLowerCase().replace(/\s+/g, '_').replace(/[^a-z0-9_]/g, '')
        : value;
      return { ...item, [field]: nextValue };
    }));
  };

  const addBusinessVariable = () => {
    const existing = new Set(businessVariables.map((item) => item.key));
    let suffix = 1;
    let key = 'custom_variable';
    while (existing.has(key)) {
      suffix += 1;
      key = `custom_variable_${suffix}`;
    }
    setBusinessVariables((current) => [...current, { key, label: 'Custom variable', value: '' }]);
  };

  const removeBusinessVariable = (index: number) => {
    setBusinessVariables((current) => current.filter((item, itemIndex) => itemIndex !== index || item.readOnly));
  };

  const [variableInsertTarget, setVariableInsertTarget] = useState<{
    element: HTMLInputElement | HTMLTextAreaElement;
    apply: (value: string) => void;
  } | null>(null);

  const rememberVariableTarget = (apply: (value: string) => void) => (
    event: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>
  ) => setVariableInsertTarget({ element: event.currentTarget, apply });

  const insertVariableToken = (token: string) => {
    if (!variableInsertTarget) {
      triggerBanner('error', 'Tap in a prompt or text field first, then tap the variable.');
      return;
    }
    const { element, apply } = variableInsertTarget;
    const start = element.selectionStart ?? element.value.length;
    const end = element.selectionEnd ?? start;
    const inserted = `{${token}}`;
    apply(`${element.value.slice(0, start)}${inserted}${element.value.slice(end)}`);
    setCopiedVariableToken(token);
    window.setTimeout(() => setCopiedVariableToken(null), 1800);
    window.requestAnimationFrame(() => {
      element.focus();
      element.setSelectionRange(start + inserted.length, start + inserted.length);
    });
  };

  const handleUnblockContact = async (contact: BlockedContact) => {
    setUnblockingContactId(contact.id);
    try {
      await unblockContact(contact.smsAccountKey, contact.customerPhone);
      setBlockedContacts(current => current.filter(item => item.id !== contact.id));
      triggerBanner('success', `${contact.customerPhone} was unblocked.`);
    } catch {
      triggerBanner('error', 'Failed to unblock the contact.');
    } finally {
      setUnblockingContactId(null);
    }
  };

  const handleBulkSms = async () => {
    const recipients = bulkSmsRecipients
      .split(/[\n,;]+/)
      .map((value) => value.trim())
      .filter(Boolean);
    const message = bulkSmsMessage.trim();
    if (recipients.length === 0) {
      triggerBanner('error', 'Add at least one mobile number, one per line or separated by commas.');
      return;
    }
    if (!message) {
      triggerBanner('error', 'Enter the generic message to send.');
      return;
    }
    const clampedRate = Math.max(1, Math.min(30, Math.round(Number(bulkSmsRatePerMinute) || 6)));
    const winStart = bulkSmsWindowStart.trim();
    const winEnd = bulkSmsWindowEnd.trim();
    if ((winStart && !winEnd) || (!winStart && winEnd)) {
      triggerBanner('error', 'Provide both From and Until times for the daily sending window, or leave both blank.');
      return;
    }
    if (winStart && winEnd && winStart >= winEnd) {
      triggerBanner('error', 'Daily sending window From time must be earlier than Until time.');
      return;
    }
    const needsFooter = bulkSmsIncludeOptOutFooter && !message.toLowerCase().includes('reply stop');
    const renderedLength = message.length + (needsFooter ? 23 : 0);
    if (renderedLength > 1600) {
      triggerBanner('error', `Rendered message is ${renderedLength}/1600 characters. Shorten the message or disable the opt-out footer.`);
      return;
    }

    const lineName = 'SMS';
    const scheduleParts: string[] = [`Rate: ${clampedRate}/min`];
    if (bulkSmsScheduledStartAt.trim()) {
      scheduleParts.push(`Start (Hobart): ${bulkSmsScheduledStartAt.trim().replace('T', ' ')}`);
    }
    if (winStart && winEnd) {
      scheduleParts.push(`Daily window: ${winStart}–${winEnd} Hobart`);
    }
    const confirmed = window.confirm(
      `Queue this campaign for ${recipients.length} number${recipients.length === 1 ? '' : 's'} from ${lineName}?\n${scheduleParts.join(' | ')}\n\n${message.slice(0, 500)}${message.length > 500 ? '…' : ''}`
    );
    if (!confirmed) return;

    setSendingBulkSms(true);
    setBulkSmsResult(null);
    try {
      const requestId = bulkSmsRequestId || (typeof crypto?.randomUUID === 'function'
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
      setBulkSmsRequestId(requestId);
      const campaign = await sendBulkSms({
        recipients,
        message,
        smsAccountKey: 'primary',
        clientRequestId: requestId,
        ratePerMinute: clampedRate,
        scheduledStartAt: bulkSmsScheduledStartAt.trim() || null,
        windowStartTime: winStart || null,
        windowEndTime: winEnd || null,
        includeOptOutFooter: bulkSmsIncludeOptOutFooter,
        hideFromThread: bulkSmsHideFromThread,
      });
      setBulkSmsResult(campaign);
      setBulkSmsCampaigns((current) => [
        campaign,
        ...current.filter((item) => item.id !== campaign.id),
      ]);
      if (campaign.duplicate) {
        triggerBanner('success', 'This campaign request was already queued.');
      } else {
        triggerBanner(
          'success',
          `Campaign queued for ${campaign.totalRecipients} recipient${campaign.totalRecipients === 1 ? '' : 's'} (${campaign.status.replace('_', ' ')}).`
        );
      }
      setBulkSmsRecipients('');
      setBulkSmsMessage('');
      setBulkSmsRequestId(null);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Bulk SMS could not be sent.');
    } finally {
      setSendingBulkSms(false);
    }
  };

  const handleCampaignAction = async (
    campaignId: string,
    action: 'pause' | 'resume' | 'cancel' | 'retry-failed',
  ) => {
    setCampaignActionId(campaignId);
    try {
      let updated: BulkSmsCampaign;
      if (action === 'pause') {
        updated = await pauseBulkSmsCampaign(campaignId);
      } else if (action === 'resume') {
        updated = await resumeBulkSmsCampaign(campaignId);
      } else if (action === 'cancel') {
        updated = await cancelBulkSmsCampaign(campaignId);
      } else {
        updated = await retryFailedBulkSmsCampaign(campaignId);
      }
      setBulkSmsCampaigns((current) =>
        current.map((item) => (item.id === campaignId ? updated : item))
      );
      if (action === 'retry-failed') {
        setFailedRecipientsByCampaign((current) => {
          const next = { ...current };
          delete next[campaignId];
          return next;
        });
        setExpandedFailedCampaignIds((current) => ({ ...current, [campaignId]: false }));
      }
      triggerBanner('success', `Campaign ${action.replace('-', ' ')} succeeded (${updated.status.replace('_', ' ')}).`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : `Failed to ${action.replace('-', ' ')} campaign.`);
    } finally {
      setCampaignActionId(null);
    }
  };

  const handleToggleFailedRecipients = async (campaignId: string) => {
    const isExpanded = Boolean(expandedFailedCampaignIds[campaignId]);
    if (isExpanded) {
      setExpandedFailedCampaignIds((current) => ({ ...current, [campaignId]: false }));
      return;
    }
    setExpandedFailedCampaignIds((current) => ({ ...current, [campaignId]: true }));
    setLoadingFailedCampaignIds((current) => ({ ...current, [campaignId]: true }));
    try {
      const detail = await fetchBulkSmsCampaignDetail(campaignId, { status: 'failed', limit: 100 });
      setFailedRecipientsByCampaign((current) => ({ ...current, [campaignId]: detail.recipients }));
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to load failed recipients.');
    } finally {
      setLoadingFailedCampaignIds((current) => ({ ...current, [campaignId]: false }));
    }
  };

  const handleAddOptOut = async () => {
    const phone = newOptOutPhone.trim();
    if (!phone) {
      triggerBanner('error', 'Enter a mobile number to opt out.');
      return;
    }
    setAddingOptOut(true);
    try {
      const created = await addBulkSmsOptOut(phone, newOptOutReason.trim() || undefined, 'primary');
      setBulkSmsOptOuts((current) => [
        created,
        ...current.filter((item) => item.customerPhone !== created.customerPhone),
      ]);
      setNewOptOutPhone('');
      setNewOptOutReason('');
      triggerBanner('success', `${created.customerPhone} added to opt-out list.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to add opt-out number.');
    } finally {
      setAddingOptOut(false);
    }
  };

  const handleRemoveOptOut = async (phone: string, smsAccountKey: 'primary' | 'secondary' = 'primary') => {
    setRemovingOptOutPhone(phone);
    try {
      await removeBulkSmsOptOut(phone, smsAccountKey);
      setBulkSmsOptOuts((current) => current.filter((item) => item.customerPhone !== phone));
      triggerBanner('success', `${phone} removed from opt-out list.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to remove opt-out number.');
    } finally {
      setRemovingOptOutPhone(null);
    }
  };

  const activeAudienceFilters = {
    startDate: audienceStartDate || undefined,
    endDate: audienceEndDate || undefined,
    includeKeywords: audienceIncludeKeywords.trim() || undefined,
    excludeKeywords: audienceExcludeKeywords.trim() || undefined,
    sortOrder: audienceSortOrder,
  };

  const handleExportMessages = async () => {
    setExportingMessages(true);
    try {
      const { blob, filename } = await downloadMessagesCsv(activeAudienceFilters);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      triggerBanner('success', 'Message CSV export downloaded.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to export messages. Please try again.');
    } finally {
      setExportingMessages(false);
    }
  };

  const handlePreviewBulkSmsAudience = async () => {
    setPreviewingAudience(true);
    try {
      const preview = await previewBulkSmsAudience({
        ...activeAudienceFilters,
        smsAccountKey: 'primary',
      });
      setAudiencePreview(preview);
      setAudienceRecipients(preview.recipients);
      triggerBanner(
        'success',
        `Found ${preview.totalCleanRecipients} clean recipient${preview.totalCleanRecipients === 1 ? '' : 's'} from ${preview.totalMatchedMessages} matched message${preview.totalMatchedMessages === 1 ? '' : 's'}.`,
      );
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to preview bulk SMS audience.');
    } finally {
      setPreviewingAudience(false);
    }
  };

  const handleRemovePreviewRecipient = (phone: string) => {
    setAudienceRecipients((current) => current.filter((item) => item.phone !== phone));
  };

  const handleTransferAudienceToBulkSms = () => {
    if (audienceRecipients.length === 0) {
      triggerBanner('error', 'No cleaned numbers available to transfer.');
      return;
    }
    const existing = bulkSmsRecipients
      .split(/[\n,;]+/)
      .map((value) => value.trim())
      .filter(Boolean);
    const seen = new Set(existing);
    const merged = [...existing];
    let addedCount = 0;
    for (const item of audienceRecipients) {
      if (!seen.has(item.phone)) {
        seen.add(item.phone);
        merged.push(item.phone);
        addedCount += 1;
      }
    }
    setBulkSmsRecipients(merged.join('\n'));
    setBulkSmsRequestId(null);
    triggerBanner(
      'success',
      addedCount > 0
        ? `Transferred ${addedCount} cleaned number${addedCount === 1 ? '' : 's'} to Bulk SMS (${merged.length} total).`
        : `All ${audienceRecipients.length} cleaned number${audienceRecipients.length === 1 ? '' : 's'} are already in Bulk SMS.`,
    );
  };

  const handleSaveBusinessVariables = async () => {
    const invalid = businessVariables.find((item) => !/^[a-z][a-z0-9_]*$/.test(item.key) || !item.label.trim());
    if (invalid) {
      triggerBanner('error', 'Every variable needs a label and a key beginning with a letter.');
      return;
    }
    if (new Set(businessVariables.map((item) => item.key)).size !== businessVariables.length) {
      triggerBanner('error', 'Variable keys must be unique.');
      return;
    }
    setSavingBusinessVariables(true);
    try {
      const result = await saveBusinessVariables(businessVariables);
      setBusinessVariables(result.variables);
      triggerBanner('success', 'Business variables saved and available to the AI immediately.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to save business variables.');
    } finally {
      setSavingBusinessVariables(false);
    }
  };

  const handleKnowledgeUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingKnowledge(true);
    try {
      await uploadKnowledgeFile(file);
      triggerBanner('success', `Successfully uploaded knowledge file "${file.name}"`);
      await fetchKnowledgeFilesList();
      setLearnedEntries(await listLearnedInformation());
    } catch (err) {
      console.error(err);
      triggerBanner('error', `Failed to upload knowledge file "${file.name}"`);
    } finally {
      setUploadingKnowledge(false);
      e.target.value = ''; // clear input
    }
  };

  const handleSaveLearnedEntry = async (entry: LearnedInformationEntry) => {
    try {
      const saved = await updateLearnedInformation(entry);
      setLearnedEntries(current => current.map(item => item.id === saved.id ? saved : item));
      setEditingLearnedId(null);
      triggerBanner('success', 'Learned rule updated.');
    } catch (err) {
      console.error(err); triggerBanner('error', err instanceof Error ? err.message : 'Failed to save learned rule.');
    }
  };

  const handleDeleteLearnedEntry = async (id: string) => {
    if (!window.confirm('Delete this learned rule? This cannot be undone.')) return;
    try {
      await deleteLearnedInformation(id);
      setLearnedEntries(current => current.filter(item => item.id !== id));
      triggerBanner('success', 'Learned rule deleted.');
    } catch (err) {
      console.error(err); triggerBanner('error', err instanceof Error ? err.message : 'Failed to delete learned rule.');
    }
  };

  const handleApproveLearnedEntry = async (id: string) => {
    try {
      const saved = await approveLearnedInformation(id);
      setLearnedEntries((current) => current.map((item) => item.id === saved.id ? saved : item));
      triggerBanner('success', saved.retrieval_enabled ? 'Learned rule approved for its scope.' : 'Approved, but kept out of replies because it contains time-sensitive or unsafe material.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to approve learned rule.');
    }
  };

  const handleArchiveLearnedEntry = async (entryId: string) => {
    try {
      const saved = await archiveLearnedInformation(entryId);
      setLearnedEntries((current) => current.map((item) => item.id === saved.id ? saved : item));
      triggerBanner('success', 'Learned rule archived (not injected into replies).');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to archive learned rule.');
    }
  };

  const handleApprovePendingLearnings = async () => {
    const pendingCount = learnedEntries.filter(entry => entry.review_status !== 'approved').length;
    if (!pendingCount) return;
    if (!window.confirm(`Approve all ${pendingCount} pending learned rule${pendingCount === 1 ? '' : 's'}? Each item will still be checked before it can be used in customer replies.`)) return;
    setApprovingPendingLearnings(true);
    try {
      const result = await approvePendingLearnedInformation();
      setLearnedEntries(await listLearnedInformation());
      setSelectedLearnedIds(new Set());
      triggerBanner('success', `${result.processed} learned rule${result.processed === 1 ? '' : 's'} approved; ${result.active} active in replies and ${result.restricted} retained for audit only.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to approve pending learned rules.');
    } finally {
      setApprovingPendingLearnings(false);
    }
  };

  const handleApproveSelectedLearnings = async () => {
    const selectedPendingIds = learnedEntries
      .filter(entry => selectedLearnedIds.has(entry.id) && entry.review_status !== 'approved')
      .map(entry => entry.id);
    if (!selectedPendingIds.length) return;
    if (!window.confirm(`Approve ${selectedPendingIds.length} selected learned rule${selectedPendingIds.length === 1 ? '' : 's'}? Each item will still be checked before it can be used in customer replies.`)) return;
    setApprovingPendingLearnings(true);
    try {
      const result = await approveSelectedLearnedInformation(selectedPendingIds);
      setLearnedEntries(await listLearnedInformation());
      setSelectedLearnedIds(new Set());
      triggerBanner('success', `${result.processed} selected learned rule${result.processed === 1 ? '' : 's'} approved; ${result.active} active in replies and ${result.restricted} retained for audit only.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to approve selected learned rules.');
    } finally {
      setApprovingPendingLearnings(false);
    }
  };

  const toggleLearnedSelection = (id: string) => {
    setSelectedLearnedIds(current => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const handlePreviewSmsPairLearnings = async () => {
    if (!window.confirm('Analyse 50 recent customer/agent SMS pairs? This creates a view-only preview and does not add, approve, delete, or send anything.')) return;
    setGeneratingSmsLearningPreview(true);
    try {
      const preview = await previewSmsPairLearnings(50);
      setSmsLearningPreview(preview);
      triggerBanner('success', `Preview complete: ${preview.candidates.length} potential guidance item${preview.candidates.length === 1 ? '' : 's'} and ${preview.rejected.length} rejected pair${preview.rejected.length === 1 ? '' : 's'}. Nothing was saved.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to generate the SMS training preview.');
    } finally {
      setGeneratingSmsLearningPreview(false);
    }
  };

  const handleImportSmsLearningCandidates = async () => {
    const candidates = smsLearningPreview?.candidates || [];
    if (!candidates.length) return;
    setImportingSmsLearningCandidates(true);
    try {
      const result = await importSmsPairLearningCandidates(candidates);
      setLearnedEntries(await listLearnedInformation());
      setSmsLearningPreview(null);
      triggerBanner('success', `${result.created} reusable SMS template${result.created === 1 ? '' : 's'} added to the review queue${result.skipped ? `; ${result.skipped} skipped.` : '.'} They are not active until approved.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to add the SMS learning candidates to review.');
    } finally {
      setImportingSmsLearningCandidates(false);
    }
  };

  const handleRedraftLearnedEntry = async (id: string) => {
    try {
      const saved = await redraftLearnedInformation(id);
      setLearnedEntries((current) => current.map((item) => item.id === saved.id ? saved : item));
      triggerBanner('success', 'AI redraft saved to the review queue. Check it, then approve or delete it.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to redraft learned rule.');
    }
  };

  const handleRedraftPendingLearnings = async () => {
    if (!window.confirm('Redraft every pending learning? They will remain in review and will not be used in customer replies until individually approved.')) return;
    setRedraftingPendingLearnings(true);
    try {
      const result = await redraftPendingLearnedInformation();
      setLearnedEntries(await listLearnedInformation());
      triggerBanner('success', `${result.processed} pending learning${result.processed === 1 ? '' : 's'} redrafted${result.failed ? `; ${result.failed} could not be processed.` : '.'}`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to redraft pending learned rules.');
    } finally {
      setRedraftingPendingLearnings(false);
    }
  };

  const handleMoveAllLearningsToReview = async () => {
    if (!window.confirm('Move every existing learned rule into the review queue? They will stop being used in AI replies until individually approved.')) return;
    try {
      const moved = await moveAllLearnedInformationToReview();
      setLearnedEntries(await listLearnedInformation());
      triggerBanner('success', `${moved} learned rule${moved === 1 ? '' : 's'} moved to review.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to move learned rules to review.');
    }
  };

  const refreshKnowledgeCurator = async () => {
    setKnowledgeCurator(await getKnowledgeCuratorState());
  };

  const handleRunKnowledgeAudit = async () => {
    if (!window.confirm('Run a manual audit of durable knowledge records? It may use AI credits, creates proposals only, and cannot activate or delete knowledge.')) return;
    setRunningKnowledgeAudit(true);
    try {
      const result = await runKnowledgeCurator();
      await refreshKnowledgeCurator();
      triggerBanner(
        result.run.error_code ? 'error' : 'success',
        `${result.run.message} ${result.run.finding_count} finding${result.run.finding_count === 1 ? '' : 's'}; ${result.run.created_proposals} new proposal${result.run.created_proposals === 1 ? '' : 's'}.`,
      );
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Knowledge audit could not run.');
    } finally {
      setRunningKnowledgeAudit(false);
    }
  };

  const handleCuratorProposal = async (proposal: KnowledgeCuratorProposal, resolution: KnowledgeCuratorResolution) => {
    setUpdatingCuratorProposalId(proposal.id);
    try {
      await resolveKnowledgeCuratorProposal(proposal.id, resolution, []);
      if (['create_merged_draft', 'create_consolidation_draft', 'create_metadata_repair_draft', 'add_safe_replacement_draft'].includes(resolution)) {
        setLearnedEntries(await listLearnedInformation());
        triggerBanner('success', 'A quarantined draft was added to the review queue. It is not active knowledge.');
      } else {
        triggerBanner('success', 'Resolution recorded. Knowledge was not changed.');
      }
      await refreshKnowledgeCurator();
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Proposal could not be updated.');
    } finally {
      setUpdatingCuratorProposalId(null);
    }
  };

  const handleCreateLearning = async (e: React.FormEvent) => {
    e.preventDefault();
    const topic = learningTopic.trim();
    const guidance = learningGuidance.trim();
    if (!topic || !guidance) return;

    setSavingLearning(true);
    try {
      const result = await createManualLearning(topic, guidance, learningScope);
      setLastSavedLearning(result.entry);
      setLearningTopic('');
      setLearningGuidance('');
      triggerBanner('success', `Learning saved to ${result.filename} for review. It is not available to the AI until approved.`);
      await fetchKnowledgeFilesList();
      setLearnedEntries(await listLearnedInformation());
    } catch (err) {
      console.error(err);
      triggerBanner(
        'error',
        err instanceof Error ? err.message : 'The learning could not be structured. Nothing was saved.',
      );
    } finally {
      setSavingLearning(false);
    }
  };

  const handleCredentialsUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingCreds(true);
    try {
      await uploadCredentialsFile(file);
      triggerBanner('success', 'Google credentials file updated. Re-initializing calendar...');
      setHasGoogleCreds(true);
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to upload credentials file.');
    } finally {
      setUploadingCreds(false);
      e.target.value = '';
    }
  };

  const formatSize = (bytes: number) => {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  const handleOpenEdit = async (file: KnowledgeFile) => {
    setActiveEditFile(file.name);
    setActiveEditFileSize(file.sizeBytes);
    setModalTab('editor');
    setEditorContent('');
    setModQuery('');
    setModResults([]);
    setTotalMatches(0);
    
    setLoadingFileContent(true);
    try {
      const res = await getKnowledgeFile(file.name);
      if (file.sizeBytes < 500 * 1024) {
        setEditorContent(res.content);
      } else {
        const lines = res.content.split('\n');
        const preview = lines.slice(0, 100).join('\n');
        setEditorContent(preview + (lines.length > 100 ? '\n... [truncated - file is too large]' : ''));
      }
    } catch (err) {
      console.error(err);
      triggerBanner('error', `Failed to load content for file "${file.name}"`);
    } finally {
      setLoadingFileContent(false);
    }
  };

  const handleSaveFileContent = async () => {
    if (!activeEditFile) return;
    setSavingFileContent(true);
    try {
      await saveKnowledgeFile(activeEditFile, editorContent);
      triggerBanner('success', `File "${activeEditFile}" saved successfully.`);
      setActiveEditFile(null);
      await fetchKnowledgeFilesList();
    } catch (err) {
      console.error(err);
      triggerBanner('error', `Failed to save file content.`);
    } finally {
      setSavingFileContent(false);
    }
  };

  const handleDeleteFile = async (filename: string) => {
    if (!window.confirm(`Are you sure you want to permanently delete "${filename}"? This will reload your knowledge base chunks.`)) {
      return;
    }
    try {
      await deleteKnowledgeFile(filename);
      triggerBanner('success', `File "${filename}" deleted successfully.`);
      await fetchKnowledgeFilesList();
      if (activeEditFile === filename) {
        setActiveEditFile(null);
      }
    } catch (err) {
      console.error(err);
      triggerBanner('error', `Failed to delete file "${filename}".`);
    }
  };

  const handleSearchMod = async () => {
    if (!activeEditFile || !modQuery.trim()) return;
    setSearchingMod(true);
    try {
      const res = await searchKnowledgeFile(activeEditFile, modQuery.trim());
      setModResults(res.results);
      setTotalMatches(res.totalMatches);
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Search failed on backend.');
    } finally {
      setSearchingMod(false);
    }
  };

  const handlePurgeIndex = async (index: number) => {
    if (!activeEditFile) return;
    if (!window.confirm("Are you sure you want to delete this row?")) return;
    try {
      const res = await purgeKnowledgeFile(activeEditFile, undefined, [index]);
      triggerBanner('success', `Successfully purged ${res.purgedCount} row.`);
      await handleSearchMod();
      await fetchKnowledgeFilesList();
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Purge request failed.');
    }
  };

  const handleBulkPurgeQuery = async (queryToPurge: string) => {
    if (!activeEditFile || !queryToPurge.trim()) return;
    if (!window.confirm(`Are you sure you want to delete ALL messages containing "${queryToPurge}"? This cannot be undone.`)) {
      return;
    }
    try {
      const res = await purgeKnowledgeFile(activeEditFile, queryToPurge.trim());
      triggerBanner('success', `Successfully bulk-purged ${res.purgedCount} rows.`);
      setModQuery('');
      setModResults([]);
      setTotalMatches(0);
      await fetchKnowledgeFilesList();
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Bulk purge request failed.');
    }
  };

  const handleBlacklistPurge = async () => {
    if (!activeEditFile) return;
    const terms = ["bank transfer", "account number", "card number", "credit card", "bank acc"];
    if (!window.confirm(`Are you sure you want to run the automatic blacklist cleaner? This will search and purge all entries containing any of these keywords: ${terms.join(', ')}.`)) {
      return;
    }
    try {
      let totalPurged = 0;
      for (const term of terms) {
        const res = await purgeKnowledgeFile(activeEditFile, term);
        totalPurged += res.purgedCount;
      }
      triggerBanner('success', `Blacklist clean complete. Purged a total of ${totalPurged} rows.`);
      await fetchKnowledgeFilesList();
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to run blacklist clean.');
    }
  };

  const handleDownloadFullFile = async () => {
    if (!activeEditFile) return;
    try {
      const res = await getKnowledgeFile(activeEditFile);
      const element = document.createElement("a");
      const file = new Blob([res.content], { type: 'application/octet-stream' });
      element.href = URL.createObjectURL(file);
      element.download = activeEditFile;
      document.body.appendChild(element);
      element.click();
      document.body.removeChild(element);
      triggerBanner('success', `File "${activeEditFile}" download started.`);
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to download file from backend.');
    }
  };

  const handleSaveSmsTemplate = async () => {
    setSavingSmsTemplate(true);
    try {
      await saveSmsTemplate(smsTemplate);
      triggerBanner('success', 'SMS Confirmation Template saved successfully.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save SMS confirmation template.');
    } finally {
      setSavingSmsTemplate(false);
    }
  };

  const handleSaveBookingReminder = async () => {
    setSavingBookingReminder(true);
    try {
      await saveBookingReminderConfig(bookingReminder);
      triggerBanner('success', 'Booking reminder settings saved.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save booking reminder settings.');
    } finally {
      setSavingBookingReminder(false);
    }
  };

  const handleSaveMinBookingNotice = async () => {
    const trimmed = minBookingNoticeInput.trim();
    const parsed = Number(trimmed);
    if (!trimmed || !Number.isInteger(parsed) || parsed < 0 || parsed > 10080) {
      triggerBanner('error', 'Minimum booking advance notice must be a whole number between 0 and 10080 minutes.');
      return;
    }
    setSavingMinBookingNotice(true);
    try {
      const baseConfig = availabilityConfig ?? await getAvailabilityConfig();
      const updatedConfig: AvailabilityConfig = {
        maxDaysAhead: baseConfig.maxDaysAhead,
        minBookingNoticeMinutes: parsed,
        weeklyHours: baseConfig.weeklyHours,
      };
      await saveAvailabilityConfig(updatedConfig);
      setAvailabilityConfig(updatedConfig);
      setMinBookingNoticeMinutes(parsed);
      setMinBookingNoticeInput(String(parsed));
      triggerBanner('success', 'Minimum booking advance notice saved.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to save minimum booking advance notice.');
    } finally {
      setSavingMinBookingNotice(false);
    }
  };

  const handleAddService = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newServiceName.trim()) return;
    const newService: Service = {
      id: `srv_${Date.now()}`,
      name: newServiceName,
      description: newServiceDesc,
      price: newServicePrice,
      duration: newServiceDuration,
      bufferMinutes: Math.max(0, Math.min(240, Math.round(Number(newServiceBufferMinutes) || 0))),
      showDuration: newServiceShowDuration,
      isActive: true,
      addonIds: newServiceAddonIds,
    };
    setServices([...services, newService]);
    setServiceAddons(current => current.map(addon => newServiceAddonIds.includes(addon.id)
      ? { ...addon, serviceIds: Array.from(new Set([...(addon.serviceIds ?? []), newService.id])) }
      : addon));
    setNewServiceName('');
    setNewServiceDesc('');
    setNewServicePrice(100);
    setNewServiceDuration(60);
    setNewServiceBufferMinutes(0);
    setNewServiceShowDuration(true);
    setNewServiceAddonIds([]);
    triggerBanner('success', 'Service added. Click Save Services to apply.');
  };

  const handleDeleteService = (id: string) => {
    setServices(services.filter(s => s.id !== id));
    setServiceAddons(current => current.map(addon => ({ ...addon, serviceIds: (addon.serviceIds ?? []).filter(serviceId => serviceId !== id) })));
    triggerBanner('success', 'Service removed. Click Save Services to apply.');
  };

  const toggleServiceBookingVisibility = (id: string) => {
    const service = services.find(item => item.id === id);
    if (!service) return;
    const willBeActive = service.isActive === false;
    setServices(current => current.map(item => item.id === id
      ? { ...item, isActive: willBeActive }
      : item));
    triggerBanner(
      'success',
      willBeActive
        ? 'Service will appear in bookings. Click Save Services to apply.'
        : 'Service will be hidden from bookings. Click Save Services to apply.',
    );
  };

  const handleDragStart = (e: React.DragEvent, index: number) => {
    setDraggedIndex(index);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', index.toString());
  };

  const handleDragOver = (e: React.DragEvent, index: number) => {
    e.preventDefault();
    if (draggedIndex === null || draggedIndex === index) return;
    
    const items = [...services];
    const draggedItem = items[draggedIndex];
    items.splice(draggedIndex, 1);
    items.splice(index, 0, draggedItem);
    
    setDraggedIndex(index);
    setServices(items);
  };

  const handleDragEnd = () => {
    setDraggedIndex(null);
    triggerBanner('success', 'Services reordered. Click Save Services to apply.');
  };

  const startEditService = (srv: Service) => {
    setEditingServiceId(srv.id);
    setEditServiceName(srv.name);
    setEditServiceDesc(srv.description);
    setEditServicePrice(srv.price);
    setEditServiceDuration(srv.duration);
    setEditServiceBufferMinutes(srv.bufferMinutes ?? 0);
    setEditServiceShowDuration(srv.showDuration !== false);
    setEditServiceAddonIds(srv.addonIds || []);
  };

  const handleUpdateService = (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingServiceId) return;

    setServices(services.map(srv => {
      if (srv.id === editingServiceId) {
        return {
          ...srv,
          name: editServiceName,
          description: editServiceDesc,
          price: editServicePrice,
          duration: editServiceDuration,
          bufferMinutes: Math.max(0, Math.min(240, Math.round(Number(editServiceBufferMinutes) || 0))),
          showDuration: editServiceShowDuration,
          addonIds: editServiceAddonIds,
        };
      }
      return srv;
    }));
    setServiceAddons(current => current.map(addon => ({
      ...addon,
      serviceIds: editServiceAddonIds.includes(addon.id)
        ? Array.from(new Set([...(addon.serviceIds ?? []), editingServiceId]))
        : (addon.serviceIds ?? []).filter(serviceId => serviceId !== editingServiceId),
    })));

    setEditingServiceId(null);
    triggerBanner('success', 'Service updated. Click Save Services to apply.');
  };

  const cancelEditService = () => {
    setEditingServiceId(null);
  };

  const handleSaveServices = async () => {
    setSavingServices(true);
    try {
      await saveServices(services);
      await saveServiceAddons(serviceAddons);
      triggerBanner('success', 'Services and add-ons configured successfully.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save services configuration.');
    } finally {
      setSavingServices(false);
    }
  };

  const handleAddQaRule = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newRuleTrigger.trim() || !newRuleReply.trim()) return;
    const newRule: QARule = {
      id: Math.random().toString(36).substr(2, 9),
      trigger: newRuleTrigger.trim(),
      reply: newRuleReply.trim()
    };
    setQaRules([...qaRules, newRule]);
    setNewRuleTrigger('');
    setNewRuleReply('');
    triggerBanner('success', 'Q&A rule added locally. Remember to click Save Rules.');
  };

  const handleDeleteQaRule = (id: string) => {
    setQaRules(qaRules.filter(r => r.id !== id));
    triggerBanner('success', 'Q&A rule removed locally. Remember to click Save Rules.');
  };

  const handleSaveQaRules = async () => {
    setSavingQaRules(true);
    try {
      await saveQARules(qaRules);
      triggerBanner('success', 'Q&A Rules configuration saved successfully.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save Q&A Rules configuration.');
    } finally {
      setSavingQaRules(false);
    }
  };

  const handleSaveFirstContact = async () => {
    for (const key of ['primary'] as const) {
      const account = firstContactConfig.accounts[key];
      if (account.enabled && !account.message.trim()) {
        triggerBanner('error', `Enter a first-contact reply message for ${firstContactConfig.labels[key]} before enabling it.`);
        return;
      }
    }
    setSavingFirstContact(true);
    try {
      const config = {
        ...firstContactConfig,
        accounts: { primary: normalizeFirstContactAccount(firstContactConfig.accounts.primary) }
      };
      const savedPrimary = await saveFirstContactAutoresponder(config);
      setFirstContactConfig(current => ({
        ...current,
        accounts: {
          ...current.accounts,
          primary: savedPrimary,
        },
      }));
      triggerBanner('success', 'First-contact auto-responder saved.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save the first-contact auto-responder.');
    } finally {
      setSavingFirstContact(false);
    }
  };

  const normalizeFirstContactAccount = (
    account: FirstContactAutoresponderConfig
  ): FirstContactAutoresponderConfig => ({
    ...account,
    cooldownDays: Math.max(1, Math.min(3650, Number(account.cooldownDays) || 1)),
    delaySeconds: Math.max(0, Math.min(3600, Number(account.delaySeconds) || 0)),
    message: account.message.trim()
  });

  const updateFirstContactAccount = (
    key: 'primary',
    update: Partial<FirstContactAutoresponderConfig>
  ) => {
    setFirstContactConfig(current => ({
      ...current,
      accounts: {
        ...current.accounts,
        [key]: { ...current.accounts[key], ...update }
      }
    }));
  };

  const updateWorkingHourField = (index: number, field: keyof WorkingHourEntry, value: string | boolean) => {
    setWorkingHours(prev =>
      prev.map((entry, i) => i === index ? { ...entry, [field]: value } : entry)
    );
  };

  const handleSaveWorkingHours = async () => {
    setSavingWorkingHours(true);
    try {
      await saveWorkingHours(workingHours);
      triggerBanner('success', 'Working hours saved. Slots will update immediately.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', 'Failed to save working hours.');
    } finally {
      setSavingWorkingHours(false);
    }
  };

  const handleSaveMobileMessage = async (clearWebhookSecret = false) => {
    const trimmedSim = androidGatewaySimNumber.trim();
    let parsedSim: number | null = null;
    if (trimmedSim !== '') {
      const num = Number(trimmedSim);
      if (!Number.isInteger(num) || num < 1 || num > 3) {
        triggerBanner('error', 'Android Gateway SIM slot must be blank or an integer between 1 and 3.');
        return;
      }
      parsedSim = num;
    }
    setSavingMmConfig(true);
    try {
      await saveMobileMessageConfig({
        outboundProvider,
        androidGatewayEnabled,
        androidGatewayUrl: androidGatewayUrl.trim(),
        androidGatewayUsername: androidGatewayUsername.trim(),
        androidGatewayPassword,
        androidGatewaySimNumber: parsedSim,
        androidGatewayWebhookSecret: clearWebhookSecret ? '' : androidGatewayWebhookSecret,
        clearAndroidGatewayWebhookSecret: clearWebhookSecret,
        mobilemessageEnabled,
        username: mmUsername.trim(),
        password: mmPassword,
        sender: mmSender.trim(),
        enabled: Boolean(mobilemessageEnabled && mmUsername.trim() && (mmPassword.trim() || mmHasPassword)),
      });
      if (mmPassword.trim()) setMmHasPassword(true);
      if (androidGatewayPassword.trim()) setHasAndroidGatewayPassword(true);
      if (clearWebhookSecret) {
        setHasAndroidGatewayWebhookSecret(false);
      } else if (androidGatewayWebhookSecret.trim()) {
        setHasAndroidGatewayWebhookSecret(true);
      }
      setMmPassword('');
      setAndroidGatewayPassword('');
      setAndroidGatewayWebhookSecret('');
      triggerBanner('success', 'SMS transport & gateway configuration saved.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to save SMS gateway configuration.');
    } finally {
      setSavingMmConfig(false);
    }
  };

  const parseListLines = (value: string): string[] =>
    value
      .split(/[\n,]+/)
      .map(item => item.trim())
      .filter(Boolean);

  const applyUserAppStatus = (
    data: Pick<
      UserAppSettings,
      'userOnline' | 'activeUserConnections' | 'lastUserLoginAt' | 'lastUserLoginDevice' | 'userLoginHistory'
    >,
  ) => {
    setUserOnline(Boolean(data.userOnline));
    setActiveUserConnections(Number(data.activeUserConnections ?? 0));
    setLastUserLoginAt(data.lastUserLoginAt ?? null);
    setLastUserLoginDevice(data.lastUserLoginDevice ?? null);
    setUserLoginHistory(Array.isArray(data.userLoginHistory) ? data.userLoginHistory.slice(0, 50) : []);
  };

  const formatLoginTimestamp = (iso: string): string => {
    const parsed = new Date(iso);
    return Number.isNaN(parsed.getTime()) ? iso : parsed.toLocaleString();
  };

  const fetchUserDiagnostics = async (category: UserAppDiagnosticCategory = userDiagnosticsCategory) => {
    setUserDiagnosticsLoading(true);
    try {
      const diagRes = await getAdminUserDiagnostics(100, category);
      setUserDiagnostics(diagRes.items);
      setUserDiagnosticsTotal(diagRes.total);
      setUserDiagnosticsError(null);
    } catch (err) {
      console.error('Failed to load user app diagnostics:', err);
      setUserDiagnosticsError(err instanceof Error ? err.message : 'Failed to load user diagnostics.');
    } finally {
      setUserDiagnosticsLoading(false);
    }
  };

  const refreshUserAppStatus = async () => {
    setRefreshingUserStatus(true);
    try {
      const [emp] = await Promise.all([
        getUserAppSettings(),
        fetchUserDiagnostics(userDiagnosticsCategory),
      ]);
      applyUserAppStatus(emp);
    } catch (err) {
      console.error('Failed to refresh user app status:', err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to refresh User App status.');
    } finally {
      setRefreshingUserStatus(false);
    }
  };

  const handleSaveUserApp = async (clearTurnSecret = false) => {
    setSavingUserApp(true);
    try {
      const saved = await saveUserAppSettings({
        userEnabled,
        userUsername: userUsername.trim() || 'user',
        userPassword,
        arrivalWindowBeforeMinutes: Math.max(
          0,
          Math.min(240, Number.isFinite(Number(arrivalWindowBeforeMinutes)) ? Number(arrivalWindowBeforeMinutes) : 30),
        ),
        arrivalWindowAfterMinutes: Math.max(
          0,
          Math.min(240, Number.isFinite(Number(arrivalWindowAfterMinutes)) ? Number(arrivalWindowAfterMinutes) : 30),
        ),
        clientManageCutoffMinutes: Math.max(0, Math.min(1440, Number(clientManageCutoffMinutes) || 0)),
        voiceCallEnabled,
        arrivalChatEnabled,
        newBookingChimeCount: Math.max(0, Math.min(10, Number(newBookingChimeCount) ?? 2)),
        notifyOnlyDuringScheduledHours,
        audioNotifyBeforeShiftMinutes: Math.max(
          0,
          Math.min(
            240,
            Number.isFinite(Number(audioNotifyBeforeShiftMinutes)) ? Number(audioNotifyBeforeShiftMinutes) : 30,
          ),
        ),
        muteAudioDuringActiveBooking,
        arrivalTriggerSmsNumbers: parseListLines(arrivalTriggerSmsNumbersText),
        arrivalTriggerSmsKeywords: parseListLines(arrivalTriggerSmsKeywordsText),
        webrtcStunUrls: parseListLines(webrtcStunUrlsText),
        webrtcTurnUrls: parseListLines(webrtcTurnUrlsText),
        webrtcTurnUsername: webrtcTurnUsername.trim(),
        webrtcTurnCredential: clearTurnSecret ? '' : webrtcTurnCredential,
        clearWebrtcTurnPassword: clearTurnSecret,
        webrtcForceRelay,
        arrivalAddress: arrivalAddress.trim(),
        arrivalParkingInstructions: arrivalParkingInstructions.trim(),
        arrivalGoogleMapsUrl: arrivalGoogleMapsUrl.trim(),
        arrivalWelcomeMessage: arrivalWelcomeMessage.trim(),
        voiceTriggerEnabled,
        voiceTriggerPhrase: voiceTriggerPhrase.trim(),
        voiceTriggerMessage1: voiceTriggerMessage1.trim(),
        voiceTriggerMessage2: voiceTriggerMessage2.trim(),
        appointmentWorkflowEnabled,
        userAssistantAiEnabled,
        appointmentGraceMinutes: Math.max(1, Math.min(60, Number(appointmentGraceMinutes) || 5)),
        appointmentFollowupIntervalMinutes: Math.max(2, Math.min(60, Number(appointmentFollowupIntervalMinutes) || 10)),
        appointmentMaxFollowups: Math.max(1, Math.min(5, Number(appointmentMaxFollowups) || 2)),
        appointmentNoShowThresholdMinutes: Math.max(5, Math.min(120, Number(appointmentNoShowThresholdMinutes) || 25)),
        appointmentIgnoreBufferOnLateReschedule,
        appointmentAutoRescheduleEnabled,
        appointmentEscalateOnConflict,
      });
      setUserEnabled(Boolean(saved.userEnabled));
      setUserUsername(saved.userUsername || 'user');
      setUserPassword('');
      setHasUserPassword(Boolean(saved.hasUserPassword));
      setArrivalWindowBeforeMinutes(Number(saved.arrivalWindowBeforeMinutes ?? 30));
      setArrivalWindowAfterMinutes(Number(saved.arrivalWindowAfterMinutes ?? 30));
      setNotifyOnlyDuringScheduledHours(saved.notifyOnlyDuringScheduledHours !== false);
      setAudioNotifyBeforeShiftMinutes(Number(saved.audioNotifyBeforeShiftMinutes ?? 30));
      setMuteAudioDuringActiveBooking(saved.muteAudioDuringActiveBooking !== false);
      setWebrtcTurnCredential('');
      setHasTurnCredential(Boolean(saved.hasTurnCredential ?? saved.hasWebrtcTurnPassword));
      setArrivalAddress(saved.arrivalAddress || '');
      setArrivalParkingInstructions(saved.arrivalParkingInstructions || '');
      setArrivalGoogleMapsUrl(saved.arrivalGoogleMapsUrl || '');
      setArrivalWelcomeMessage(saved.arrivalWelcomeMessage ?? DEFAULT_ARRIVAL_WELCOME_MESSAGE);
      setVoiceTriggerEnabled(Boolean(saved.voiceTriggerEnabled));
      setVoiceTriggerPhrase(saved.voiceTriggerPhrase ?? DEFAULT_VOICE_TRIGGER_PHRASE);
      setVoiceTriggerMessage1(saved.voiceTriggerMessage1 ?? DEFAULT_VOICE_TRIGGER_MESSAGE_1);
      setVoiceTriggerMessage2(saved.voiceTriggerMessage2 ?? DEFAULT_VOICE_TRIGGER_MESSAGE_2);
      setAppointmentWorkflowEnabled(Boolean(saved.appointmentWorkflowEnabled));
      setUserAssistantAiEnabled(saved.userAssistantAiEnabled !== false);
      setAppointmentGraceMinutes(Number(saved.appointmentGraceMinutes ?? 5));
      setAppointmentFollowupIntervalMinutes(Number(saved.appointmentFollowupIntervalMinutes ?? 10));
      setAppointmentMaxFollowups(Number(saved.appointmentMaxFollowups ?? 2));
      setAppointmentNoShowThresholdMinutes(Number(saved.appointmentNoShowThresholdMinutes ?? 25));
      setAppointmentIgnoreBufferOnLateReschedule(saved.appointmentIgnoreBufferOnLateReschedule !== false);
      setAppointmentAutoRescheduleEnabled(saved.appointmentAutoRescheduleEnabled !== false);
      setAppointmentEscalateOnConflict(saved.appointmentEscalateOnConflict !== false);
      applyUserAppStatus(saved);
      triggerBanner('success', 'User App, arrival window, and voice calling settings saved.');
    } catch (err) {
      console.error(err);
      triggerBanner('error', err instanceof Error ? err.message : 'Failed to save User App settings.');
    } finally {
      setSavingUserApp(false);
    }
  };

  const webhookUrl = `${window.location.origin}/webhooks/sms`;
  const androidWebhookUrl = `${window.location.origin}/webhook/inbound`;

  const copyWebhookUrl = () => {
    navigator.clipboard.writeText(webhookUrl);
    setCopiedWebhook(true);
    setTimeout(() => setCopiedWebhook(false), 3000);
  };

  const copyAndroidWebhookUrl = () => {
    navigator.clipboard.writeText(androidWebhookUrl);
    setCopiedAndroidWebhook(true);
    setTimeout(() => setCopiedAndroidWebhook(false), 3000);
  };

  const widgetBaseUrl = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'
    ? 'https://tori.passistant.biz'
    : window.location.origin;
  const bookingInlineScriptUrl = `${widgetBaseUrl}/booking-inline.js`;

  const embedScriptCode = `<div id="booking-container" data-api-base="${widgetBaseUrl}"></div>\n<script type="module" src="${bookingInlineScriptUrl}"></script>`;

  const embedIframeCode = `<iframe src="${widgetBaseUrl}/booking" width="100%" height="800" style="border:none; border-radius:12px;"></iframe>`;

  const copyScriptCode = () => {
    navigator.clipboard.writeText(embedScriptCode);
    setCopiedEmbed(true);
    setTimeout(() => setCopiedEmbed(false), 3000);
  };

  const copyIframeCode = () => {
    navigator.clipboard.writeText(embedIframeCode);
    setCopiedIframe(true);
    setTimeout(() => setCopiedIframe(false), 3000);
  };

  const handleAddAddon = (event: React.FormEvent) => {
    event.preventDefault();
    if (!newAddonName.trim()) return;
    const addon: ServiceAddon = {
      id: `addon_${Date.now()}`,
      name: newAddonName.trim(),
      description: newAddonDescription.trim(),
      price: Math.max(0, newAddonPrice),
      extraTime: Math.max(0, newAddonExtraTime),
      serviceIds: newAddonServiceIds,
    };
    setServiceAddons(current => [...current, addon]);
    setServices(current => current.map(service => newAddonServiceIds.includes(service.id)
      ? { ...service, addonIds: Array.from(new Set([...(service.addonIds || []), addon.id])) }
      : service));
    setNewAddonName('');
    setNewAddonDescription('');
    setNewAddonPrice(0);
    setNewAddonExtraTime(0);
    setNewAddonServiceIds([]);
    triggerBanner('success', 'Add-on added. Click Save services and add-ons to apply.');
  };

  const toggleAddonService = (addonId: string, serviceId: string) => {
    setServiceAddons(current => current.map(addon => {
      if (addon.id !== addonId) return addon;
      const existingServiceIds = addon.serviceIds ?? [];
      const serviceIds = existingServiceIds.includes(serviceId)
        ? existingServiceIds.filter(id => id !== serviceId)
        : [...existingServiceIds, serviceId];
      return { ...addon, serviceIds };
    }));
    setServices(current => current.map(service => {
      if (service.id !== serviceId) return service;
      const addonIds = service.addonIds || [];
      return {
        ...service,
        addonIds: addonIds.includes(addonId) ? addonIds.filter(id => id !== addonId) : [...addonIds, addonId],
      };
    }));
  };

  const handleDeleteAddon = (addonId: string) => {
    setServiceAddons(current => current.filter(addon => addon.id !== addonId));
    setServices(current => current.map(service => ({ ...service, addonIds: (service.addonIds || []).filter(id => id !== addonId) })));
    triggerBanner('success', 'Add-on removed. Click Save services and add-ons to apply.');
  };

  const bulkSmsRecipientCount = bulkSmsRecipients
    .split(/[\n,;]+/)
    .map((value) => value.trim())
    .filter(Boolean).length;

  const bulkSmsNeedsFooter =
    bulkSmsIncludeOptOutFooter && !bulkSmsMessage.toLowerCase().includes('reply stop');
  const bulkSmsRenderedCharCount = bulkSmsMessage.length + (bulkSmsNeedsFooter ? 23 : 0);

  const formatHobartDateTime = (iso: string | null | undefined): string => {
    if (!iso) return '—';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString('en-AU', {
      timeZone: 'Australia/Hobart',
      dateStyle: 'short',
      timeStyle: 'short',
    });
  };

  const getBulkSmsStatusBadge = (status: BulkSmsCampaign['status']): { label: string; className: string } => {
    switch (status) {
      case 'running':
        return { label: 'Running', className: 'bg-indigo-100 text-indigo-800 border-indigo-200' };
      case 'scheduled':
        return { label: 'Scheduled', className: 'bg-sky-100 text-sky-800 border-sky-200' };
      case 'waiting_window':
        return { label: 'Waiting window', className: 'bg-amber-100 text-amber-800 border-amber-200' };
      case 'paused':
        return { label: 'Paused', className: 'bg-slate-200 text-slate-700 border-slate-300' };
      case 'completed':
        return { label: 'Completed', className: 'bg-emerald-100 text-emerald-800 border-emerald-200' };
      case 'completed_with_failures':
        return { label: 'Completed (failures)', className: 'bg-amber-100 text-amber-900 border-amber-300' };
      case 'cancelled':
        return { label: 'Cancelled', className: 'bg-rose-100 text-rose-800 border-rose-200' };
    }
  };

  return (
    <div className="flex-1 overflow-y-auto bg-slate-50 p-1 sm:p-3 md:p-6 font-sans">
      <div className="w-full max-w-none mx-auto flex flex-col gap-2 sm:gap-3 md:gap-6">
        
        {/* Title */}
        <div className="flex justify-between items-center pb-2 border-b border-slate-200">
          <div>
            <h1 className="text-xl font-bold text-slate-900">System Configuration</h1>
            <p className="text-xs text-slate-500 mt-0.5">Manage agent prompts, RAG documents, and calendar bindings.</p>
          </div>
          <button
            onClick={() => {
              loadAllSettings();
              fetchKnowledgeFilesList();
            }}
            className="flex items-center gap-1.5 bg-white border border-slate-350 hover:bg-slate-50 text-slate-700 text-xs px-3 py-1.5 rounded-lg shadow-sm font-semibold transition-all cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>

        {/* Banner Alert */}
        {banner && (
          <div
            className={`p-3.5 rounded-lg border text-xs font-semibold flex items-center gap-2.5 shadow-sm transition-all duration-355 ${
              banner.type === 'success'
                ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                : 'bg-rose-50 text-rose-800 border-rose-200'
            }`}
          >
            {banner.type === 'success' ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
            ) : (
              <AlertCircle className="w-4 h-4 text-rose-600 shrink-0" />
            )}
            <span>{banner.message}</span>
          </div>
        )}

        {loadingSettings && (
          <div className="rounded-lg border border-indigo-100 bg-indigo-50 px-3 py-2 text-[10px] font-semibold text-indigo-700 flex items-center gap-2">
            <RefreshCw className="w-3.5 h-3.5 animate-spin" /> Refreshing saved settings...
          </div>
        )}
        {settingsConnectionError && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-start gap-2">
              <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
              <span><strong>Production settings are temporarily unavailable in this page.</strong> Saved values have not been erased. Retry before editing or saving.</span>
            </div>
            <button
              type="button"
              onClick={loadAllSettings}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-[10px] font-bold text-rose-800 hover:bg-rose-100 cursor-pointer shrink-0"
            >
              Retry connection
            </button>
          </div>
        )}
        <style>{`@media (max-width: 767px) {
          details.settings-section > summary { list-style: none; cursor: pointer; }
          details.settings-section > summary::-webkit-details-marker { display: none; }
          details.settings-section > summary::after { content: '⌄'; margin-left: auto; font-size: 18px; color: #64748b; transition: transform 150ms ease; }
          details.settings-section[open] > summary::after { transform: rotate(180deg); }
        }
        }`}</style>

        {/* Today's Note for Tori (Temporary Context) */}
        <section
          aria-label="Today's Note for Tori"
          className="bg-white rounded-xl shadow-sm border border-amber-200/80 overflow-hidden"
        >
          <div className="p-3 sm:p-4 border-b border-amber-100 bg-amber-50/50 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-8 h-8 rounded-lg bg-amber-100 text-amber-700 flex items-center justify-center shrink-0">
                <MessageSquare className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <h2 className="font-bold text-slate-900 text-sm">Today&apos;s Note for Tori (Temporary Context)</h2>
                <p className="text-[11px] text-slate-600">
                  Short-term context Tori only mentions when relevant to what a client asks.
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {dailyNoteActive ? (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-700">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                  Active · {dailyNoteExpiresAt ? `Expires ${formatHobartDateTime(dailyNoteExpiresAt)}` : 'Until cleared'}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-100 px-2.5 py-1 text-[11px] font-semibold text-slate-600">
                  <span className="w-1.5 h-1.5 rounded-full bg-slate-400" />
                  Inactive / None
                </span>
              )}
            </div>
          </div>
          <div className="p-3 sm:p-4 space-y-2.5">
            <textarea
              value={dailyNoteText}
              onChange={(e) => setDailyNoteText(e.target.value)}
              maxLength={2000}
              rows={3}
              disabled={savingDailyNote}
              placeholder="e.g. New phone number today — if anyone asks why I didn't reply yesterday, say I changed my number because someone was annoying me."
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100 resize-y disabled:bg-slate-50"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
                <span className="font-medium tabular-nums">{dailyNoteText.length}/2000</span>
                {dailyNoteUpdatedAt && (
                  <span>Updated {formatHobartDateTime(dailyNoteUpdatedAt)}</span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-600">
                  <Clock className="w-3.5 h-3.5 text-slate-400" />
                  <span>Auto-expire:</span>
                  <select
                    value={dailyNoteExpiresPreset}
                    onChange={(e) => setDailyNoteExpiresPreset(e.target.value as DailyAgentNoteExpiryPreset)}
                    disabled={savingDailyNote}
                    className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-700 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                  >
                    <option value="end_of_today">End of today</option>
                    <option value="24h">24 hours</option>
                    <option value="48h">48 hours</option>
                    <option value="7d">7 days</option>
                    <option value="never">Until cleared</option>
                  </select>
                </label>
                <button
                  type="button"
                  onClick={handleClearDailyNote}
                  disabled={savingDailyNote || (!dailyNoteActive && !dailyNoteText.trim())}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer transition-colors"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  Clear
                </button>
                <button
                  type="button"
                  onClick={handleSaveDailyNote}
                  disabled={savingDailyNote}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer transition-colors shadow-sm"
                >
                  {savingDailyNote ? (
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Check className="w-3.5 h-3.5" />
                  )}
                  Save Note
                </button>
              </div>
            </div>
          </div>
        </section>

        <div className="grid grid-cols-1 gap-2 sm:gap-3 md:gap-6">
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-3">
                <div className="w-9 h-9 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center shrink-0">
                  <Cpu className="w-4.5 h-4.5" />
                </div>
                <div>
                  <h2 className="font-bold text-slate-800 text-sm">Business Assistant</h2>
                  <p className="text-[10px] text-slate-500 mt-0.5">Onboarding, business rules, curator questions, customer-agent refinements and general help.</p>
                </div>
              </summary>
              <div className="flex items-start justify-between gap-4 border-b border-slate-100 p-4">
                <div className="flex min-w-0 items-start gap-3">
                  <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-slate-800">Pre-authorise routine code deployments</p>
                    <p className="mt-0.5 text-[10px] leading-relaxed text-slate-500">
                      When enabled, successfully verified ordinary coding tasks may deploy automatically. Failed checks,
                      protected workflows, file deletions, and infrastructure, runtime or credential changes still require
                      the existing explicit approval safeguards. This setting is stored for this application and defaults off.
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={routineCodeDeploymentPreAuthorised}
                  aria-label="Pre-authorise routine code deployments"
                  disabled={savingReleasePreAuthorisation}
                  onClick={handleReleasePreAuthorisationToggle}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer ${routineCodeDeploymentPreAuthorised ? 'bg-emerald-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute top-1 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${routineCodeDeploymentPreAuthorised ? 'left-6' : 'left-1'}`} />
                </button>
              </div>
              <div className="p-2 sm:p-3">
                <OperationsAIChat />
              </div>
            </details>
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-3">
                <div className="w-9 h-9 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center shrink-0">
                  <BellRing className="w-4.5 h-4.5" />
                </div>
                <div>
                  <h2 className="font-bold text-slate-800 text-sm">Device Alerts &amp; Display</h2>
                  <p className="text-[10px] text-slate-500 mt-0.5">Choose how this portal behaves and sounds.</p>
                </div>
              </summary>

              <div className="p-4 flex items-center justify-between gap-4 border-b border-slate-100">
                <div className="flex items-center gap-3 min-w-0">
                  <MessageSquare className="w-4 h-4 text-slate-500 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-slate-800">Message avatars</p>
                    <p className="text-[10px] text-slate-500 mt-0.5">Show the circular avatar beside each conversation.</p>
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={showMessageAvatars}
                  aria-label="Show message avatars"
                  disabled={savingMessageDisplay}
                  onClick={handleMessageAvatarToggle}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer disabled:opacity-50 ${showMessageAvatars ? 'bg-indigo-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${showMessageAvatars ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>

              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-100">
                <div className="flex items-start gap-3 min-w-0">
                  <Trash2 className="w-4 h-4 text-rose-600 mt-0.5 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-slate-800">Clear pending AI drafts</p>
                    <p className="text-[10px] text-slate-500 mt-0.5">Remove every unsent AI reply currently waiting for approval.</p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={clearingPendingDrafts}
                  onClick={handleClearPendingDrafts}
                  className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-rose-200 bg-white px-3 py-2 text-[10px] font-bold text-rose-700 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer shrink-0"
                >
                  {clearingPendingDrafts ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                  {clearingPendingDrafts ? 'Clearing…' : 'Clear all drafts'}
                </button>
              </div>

              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-100">
                <div className="flex items-start gap-3 min-w-0">
                  <RefreshCw className="w-4 h-4 text-amber-600 mt-0.5 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-slate-800">Clear review tags</p>
                    <p className="text-[10px] text-slate-500 mt-0.5">Remove stale review markers that do not have a pending draft. No messages are sent.</p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={clearingReviewTags}
                  onClick={handleClearReviewTags}
                  className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-amber-200 bg-white px-3 py-2 text-[10px] font-bold text-amber-700 hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer shrink-0"
                >
                  {clearingReviewTags ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                  {clearingReviewTags ? 'Clearing…' : 'Clear review tags'}
                </button>
              </div>

              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-100">
                <div className="flex items-start gap-3 min-w-0">
                  <RefreshCw className="w-4 h-4 text-indigo-600 mt-0.5 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-slate-800">Catch-up window</p>
                    <p className="text-[10px] text-slate-500 mt-0.5">Refresh processes every unanswered message received within this rolling number of days. Older messages are skipped and create no drafts.</p>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <input
                    type="number"
                    min="1"
                    max="30"
                    value={catchUpLookbackDays}
                    onChange={(event) => setCatchUpLookbackDays(Number(event.target.value))}
                    aria-label="Catch-up window in days"
                    className="w-16 rounded-lg border border-slate-300 px-2 py-2 text-center text-xs font-bold text-slate-800"
                  />
                  <span className="text-[10px] font-semibold text-slate-500">days</span>
                  <button
                    type="button"
                    disabled={savingCatchUpWindow}
                    onClick={handleSaveCatchUpWindow}
                    className="rounded-lg border border-indigo-200 bg-white px-3 py-2 text-[10px] font-bold text-indigo-700 hover:bg-indigo-50 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                  >
                    {savingCatchUpWindow ? 'Saving…' : 'Save'}
                  </button>
                </div>
              </div>

              <div className="p-4 space-y-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex items-start gap-3 min-w-0">
                    <BellRing className="w-4 h-4 text-amber-600 mt-0.5 shrink-0" />
                    <div className="min-w-0">
                      <p className="text-xs font-bold text-slate-800">Customer arrival air-raid siren</p>
                      <p className="text-[10px] text-slate-500 mt-0.5">Sounds only when the customer says they have arrived. This setting applies only to this browser on this device.</p>
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={incomingAlarmEnabled}
                    aria-label="Customer arrival siren on this device"
                    onClick={handleIncomingAlarmToggle}
                    className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${incomingAlarmEnabled ? 'bg-amber-500' : 'bg-slate-300'}`}
                  >
                    <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${incomingAlarmEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                  </button>
                </div>

                <div className="flex flex-col sm:flex-row sm:items-center gap-3 sm:pl-7">
                  <div className="flex items-center gap-2 flex-1 min-w-0">
                    <Volume2 className="w-4 h-4 text-slate-500 shrink-0" />
                    <input
                      type="range"
                      min="0"
                      max="100"
                      value={incomingAlarmVolume}
                      onChange={(event) => handleIncomingAlarmVolume(Number(event.target.value))}
                      aria-label="Customer arrival siren volume"
                      className="w-full accent-amber-500"
                    />
                    <span className="text-[10px] font-bold text-slate-600 w-9 text-right">{incomingAlarmVolume}%</span>
                  </div>
                  <button
                    type="button"
                    onClick={handleTestIncomingAlarm}
                    className={`px-3 py-2 rounded-lg text-xs font-bold cursor-pointer border ${testingIncomingAlarm ? 'bg-red-50 text-red-700 border-red-200' : 'bg-amber-50 text-amber-800 border-amber-200 hover:bg-amber-100'}`}
                  >
                    {testingIncomingAlarm ? 'Stop Siren' : 'Test Siren'}
                  </button>
                </div>
                <p className="text-[10px] text-slate-500 sm:pl-7">The device's physical volume and browser tab sound permission still control the maximum loudness.</p>
              </div>
            </details>
            
            {/* Business Variables Section */}
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <BookOpen className="w-5 h-5 text-indigo-600" />
                  <div>
                    <h2 className="font-bold text-slate-800 text-sm">Business Variables</h2>
                    <p className="text-[10px] text-slate-500 mt-0.5">See every available token here, then open Manage Variables only when you need to edit values.</p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setShowVariableEditor((current) => !current)}
                  className="flex items-center gap-1.5 bg-white hover:bg-slate-50 text-indigo-700 border border-indigo-200 text-xs px-3 py-2 rounded-lg font-bold cursor-pointer shrink-0"
                >
                  {showVariableEditor ? <X className="w-3.5 h-3.5" /> : <Edit className="w-3.5 h-3.5" />}
                  {showVariableEditor ? 'Close Editor' : 'Manage Variables'}
                </button>
              </summary>
              <div className="p-3 sm:p-5 flex flex-col gap-4">
                <div className="rounded-lg border border-indigo-100 bg-indigo-50/60 p-3 text-[10px] leading-relaxed text-indigo-900">
                  Non-empty business values are supplied to the AI automatically. Tap a prompt first, then tap any token below to insert it at the cursor.
                </div>

                <div>
                  <h3 className="text-[10px] font-bold uppercase tracking-wide text-slate-500 mb-2">Built-in application tokens</h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {BUILT_IN_TEMPLATE_VARIABLES.map((variable) => (
                      <button
                        key={variable.key}
                        type="button"
                        onClick={() => insertVariableToken(variable.key)}
                        className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-left hover:border-indigo-300 hover:bg-indigo-50 cursor-pointer"
                      >
                        <span className="min-w-0">
                          <span className="block text-[11px] font-semibold text-slate-700">{variable.label}</span>
                          <span className="block text-[9px] text-slate-400">{variable.scope}</span>
                        </span>
                          <code className="text-[10px] font-bold text-indigo-700 shrink-0">{copiedVariableToken === variable.key ? 'Inserted' : `{${variable.key}}`}</code>
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <h3 className="text-[10px] font-bold uppercase tracking-wide text-slate-500 mb-2">Business detail tokens</h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {businessVariables.map((variable) => (
                      <button
                        key={variable.key}
                        type="button"
                        onClick={() => insertVariableToken(variable.key)}
                        className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-3 py-2 text-left hover:border-indigo-300 hover:bg-indigo-50 cursor-pointer"
                      >
                        <span className="flex items-center gap-2 min-w-0">
                          <span className={`h-2 w-2 rounded-full shrink-0 ${variable.value.trim() ? 'bg-emerald-500' : 'bg-slate-300'}`} />
                          <span className="min-w-0">
                            <span className="flex items-center gap-1.5">
                              <span className="block truncate text-[11px] font-semibold text-slate-700">{variable.label}</span>
                              <span className="text-[9px] font-mono text-slate-400">({variable.key})</span>
                            </span>
                            <span className="block text-[9px] text-slate-400 truncate">{variable.description || (variable.value.trim() ? 'Value saved' : 'No value set')}</span>
                          </span>
                        </span>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <span className={`text-[8px] font-bold uppercase px-1.5 py-0.5 rounded ${variable.required || variable.required_status === 'required' ? 'bg-amber-100 text-amber-800 border border-amber-200' : 'bg-slate-100 text-slate-600 border border-slate-200'}`}>
                            {variable.required || variable.required_status === 'required' ? 'Required' : 'Optional'}
                          </span>
                          <code className="text-[10px] font-bold text-indigo-700">{copiedVariableToken === variable.key ? 'Inserted' : (variable.token || `{${variable.key}}`)}</code>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>

                {showVariableEditor && (
                  <div className="mt-1 rounded-xl border border-indigo-200 bg-slate-50 p-3 sm:p-4 flex flex-col gap-3">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <h3 className="text-xs font-bold text-slate-800">Manage business details</h3>
                        <p className="text-[9px] text-slate-500 mt-0.5">Changes take effect after Save Variables.</p>
                      </div>
                      <button
                        type="button"
                        onClick={addBusinessVariable}
                        className="flex items-center gap-1 rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-[10px] font-bold text-indigo-700 hover:bg-indigo-50 cursor-pointer"
                      >
                        <Plus className="w-3 h-3" /> Add custom
                      </button>
                    </div>
                    {businessVariables.map((variable, index) => (
                      <div key={`${variable.key}-${index}`} className="grid grid-cols-1 lg:grid-cols-[minmax(140px,0.8fr)_minmax(150px,0.9fr)_minmax(220px,1.6fr)_32px] gap-2 items-start rounded-lg border border-slate-200 bg-white p-2.5">
                        <input
                          aria-label="Variable label"
                          value={variable.label}
                          onChange={(event) => updateBusinessVariable(index, 'label', event.target.value)}
                          disabled={variable.readOnly}
                          className="w-full text-xs border border-slate-300 rounded-lg p-2 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:bg-slate-100 disabled:text-slate-500"
                          placeholder="Display label"
                        />
                        <div className="flex items-center rounded-lg border border-slate-300 bg-white focus-within:ring-2 focus-within:ring-indigo-500">
                          <span className="pl-2 text-xs font-mono text-slate-400">{'{'}</span>
                          <input
                            aria-label="Variable token"
                            value={variable.key}
                            onChange={(event) => updateBusinessVariable(index, 'key', event.target.value)}
                            disabled={variable.readOnly}
                            className="min-w-0 flex-1 border-0 bg-transparent py-2 text-xs font-mono focus:outline-none disabled:text-slate-500"
                            placeholder="variable_name"
                          />
                          <span className="pr-2 text-xs font-mono text-slate-400">{'}'}</span>
                        </div>
                        <input
                          aria-label="Variable value"
                          value={variable.value}
                          onChange={(event) => updateBusinessVariable(index, 'value', event.target.value)}
                          disabled={variable.readOnly}
                          className="w-full text-xs border border-slate-300 rounded-lg p-2 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:bg-slate-100 disabled:text-slate-500"
                          placeholder={variable.readOnly ? 'Managed from Services add-ons' : 'Business value'}
                        />
                        {variable.readOnly ? <span className="flex h-8 items-center justify-center text-[9px] font-bold text-slate-400" title="Managed from Services add-ons">Auto</span> : <button
                          type="button"
                          onClick={() => removeBusinessVariable(index)}
                          title={`Remove ${variable.label || variable.key}`}
                          className="h-8 w-8 flex items-center justify-center rounded-lg text-slate-500 hover:text-rose-600 hover:bg-rose-50 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>}
                      </div>
                    ))}
                    <div className="pt-2 border-t border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                      <p className="text-[9px] text-slate-500">Keys use lowercase letters, numbers, and underscores.</p>
                      <button
                        type="button"
                        onClick={handleSaveBusinessVariables}
                        disabled={savingBusinessVariables}
                        className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs px-4 py-2 rounded-lg font-bold cursor-pointer disabled:opacity-50"
                      >
                        {savingBusinessVariables ? 'Saving...' : 'Save Variables'}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </details>

            {/* Photos & Media Section */}
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <Image className="w-5 h-5 text-indigo-600" />
                  <div>
                    <h2 className="font-bold text-slate-800 text-sm">Photos &amp; Media</h2>
                    <p className="text-[10px] text-slate-500 mt-0.5">Manage your provider avatar, AI photos available for MMS, and landing page photos &amp; videos.</p>
                  </div>
                </div>
              </summary>
              <div className="p-3 sm:p-5 flex flex-col gap-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3 sm:p-4">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="size-14 shrink-0 overflow-hidden rounded-full border border-slate-200 bg-slate-200 flex items-center justify-center">
                      {providerAvatarLoadFailed ? (
                        <span className="text-base font-bold text-slate-600">T</span>
                      ) : (
                        <img
                          src={getProviderAvatarUrl(providerAvatarUrl)}
                          alt="Provider avatar"
                          onError={() => setProviderAvatarLoadFailed(true)}
                          className="size-full object-cover"
                        />
                      )}
                    </div>
                    <div className="min-w-0">
                      <h3 className="text-xs font-bold text-slate-800">Provider Photo / Avatar</h3>
                      <p className="text-[10px] text-slate-500 mt-0.5">
                        Shown on the public booking confirmation and client arrival header. Accepts JPG, PNG, or WebP.
                      </p>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <input
                      ref={providerAvatarInputRef}
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={handleProviderAvatarUpload}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={uploadingProviderAvatar || deletingProviderAvatar}
                      onClick={() => providerAvatarInputRef.current?.click()}
                      className="flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 px-3 py-2 text-xs font-bold text-white cursor-pointer"
                    >
                      {uploadingProviderAvatar ? (
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <UploadCloud className="w-3.5 h-3.5" />
                      )}
                      {uploadingProviderAvatar ? 'Uploading...' : 'Upload Photo'}
                    </button>
                    {hasCustomProviderAvatar && (
                      <button
                        type="button"
                        disabled={uploadingProviderAvatar || deletingProviderAvatar}
                        onClick={handleProviderAvatarReset}
                        className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-50 px-3 py-2 text-xs font-bold text-slate-700 cursor-pointer"
                      >
                        <Trash2 className="w-3.5 h-3.5 text-slate-500" />
                        {deletingProviderAvatar ? 'Resetting...' : 'Reset to Default'}
                      </button>
                    )}
                  </div>
                </div>

                <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3 sm:p-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="min-w-0">
                      <h3 className="text-xs font-bold text-slate-800">AI Photos (for MMS)</h3>
                      <p className="text-[10px] text-slate-500 mt-0.5">
                        Upload photos the AI can send via MMS when a client asks for additional photos (requires Android SMS Gateway; max 1.5 MB per photo, descriptions up to 120 chars).
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      <input
                        type="text"
                        value={aiPhotoLabel}
                        onChange={e => setAiPhotoLabel(e.target.value)}
                        placeholder="Optional description (e.g. Face, Outfit)"
                        maxLength={120}
                        className="w-56 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-800 outline-none focus:border-indigo-400"
                      />
                      <input
                        ref={aiPhotoInputRef}
                        type="file"
                        multiple
                        accept="image/jpeg,image/png,image/webp"
                        onChange={handleAiPhotosUpload}
                        className="hidden"
                      />
                      <button
                        type="button"
                        data-testid="upload-ai-photos-button"
                        disabled={uploadingAiPhotos}
                        onClick={() => aiPhotoInputRef.current?.click()}
                        className="flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 px-3 py-2 text-xs font-bold text-white cursor-pointer"
                      >
                        {uploadingAiPhotos ? (
                          <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <UploadCloud className="w-3.5 h-3.5" />
                        )}
                        {uploadingAiPhotos ? 'Uploading...' : 'Upload Photos'}
                      </button>
                    </div>
                  </div>

                  {aiPhotos.length > 0 && (
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-1">
                      {aiPhotos.map(photo => {
                        const draftLabel = aiPhotoDraftLabels[photo.id] ?? photo.label ?? '';
                        const isBusy = updatingAiPhotoId === photo.id;
                        const isLabelUnchanged = draftLabel.trim() === (photo.label ?? '').trim();
                        const isOkToShare = photo.okToShare !== false;
                        return (
                          <div key={photo.id} className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs flex flex-col">
                            <div className="aspect-square w-full bg-slate-100 overflow-hidden">
                              <img
                                src={`${API_BASE}${photo.url}`}
                                alt={photo.label || 'AI photo'}
                                className="h-full w-full object-cover"
                              />
                            </div>
                            <div className="flex flex-col gap-2 p-2.5">
                              <div className="flex items-center justify-between gap-1.5">
                                <span
                                  className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                    isOkToShare
                                      ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                                      : 'bg-slate-100 text-slate-600 border border-slate-200'
                                  }`}
                                >
                                  {isOkToShare ? 'OK to share' : 'Library only'}
                                </span>
                                <div className="flex items-center gap-1 shrink-0">
                                  <span className="text-[10px] text-slate-500">{Math.max(1, Math.round(photo.sizeBytes / 1024))} KB</span>
                                  <button
                                    type="button"
                                    data-testid={`delete-ai-photo-${photo.id}`}
                                    disabled={deletingAiPhotoId === photo.id || isBusy}
                                    onClick={() => void handleDeleteAiPhoto(photo.id)}
                                    aria-label={`Delete ${photo.label || 'Photo'}`}
                                    title="Delete photo"
                                    className="rounded-lg p-1 text-rose-600 hover:bg-rose-50 disabled:opacity-50 cursor-pointer shrink-0"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                              </div>
                              <div className="flex items-center gap-1.5">
                                <input
                                  type="text"
                                  data-testid={`edit-ai-photo-label-${photo.id}`}
                                  value={draftLabel}
                                  onChange={e => setAiPhotoDraftLabels(prev => ({ ...prev, [photo.id]: e.target.value }))}
                                  placeholder="Name / description..."
                                  maxLength={120}
                                  disabled={isBusy}
                                  className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-800 outline-none focus:border-indigo-400 disabled:bg-slate-50"
                                />
                                <button
                                  type="button"
                                  data-testid={`save-ai-photo-label-${photo.id}`}
                                  disabled={isBusy || isLabelUnchanged}
                                  onClick={() => void handleSaveAiPhotoLabel(photo)}
                                  className="rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 px-2 py-1 text-[10px] font-bold text-white cursor-pointer shrink-0"
                                >
                                  Save
                                </button>
                              </div>
                              <label className="flex items-center gap-1.5 text-[11px] font-medium text-slate-700 cursor-pointer select-none">
                                <input
                                  type="checkbox"
                                  data-testid={`ok-to-share-ai-photo-${photo.id}`}
                                  checked={isOkToShare}
                                  disabled={isBusy}
                                  onChange={event => void handleToggleAiPhotoOkToShare(photo, event.target.checked)}
                                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                                />
                                <span>OK to share</span>
                              </label>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3 sm:p-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="text-xs font-bold text-slate-800">Landing Page Photos &amp; Videos</h3>
                      <p className="text-[10px] text-slate-500 mt-0.5">
                        Replace the hero image, 6 gallery photos (JPG, PNG, or WebP, max 5 MB), and 2 gallery videos (MP4 or WebM, max 25 MB) without redeploying.
                      </p>
                    </div>
                    <a
                      href="/?edit=1"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 shrink-0 self-start sm:self-center rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-50 transition-colors"
                    >
                      <Edit className="w-3.5 h-3.5" />
                      Edit Website Directly
                    </a>
                  </div>

                  {landingMediaLoadError && (
                    <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                      {landingMediaLoadError}
                    </div>
                  )}

                  {landingMedia.length > 0 && (
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 pt-1">
                      {landingMedia.map(item => {
                        const isUploading = uploadingLandingSlotId === item.slotId;
                        const isResetting = deletingLandingSlotId === item.slotId;
                        const isBusy = isUploading || isResetting;
                        const slotError = landingMediaErrors[item.slotId];
                        const accept =
                          item.kind === 'video'
                            ? 'video/mp4,video/webm'
                            : 'image/jpeg,image/png,image/webp';
                        const mediaSrc = `${API_BASE}${item.url}`;

                        return (
                          <div
                            key={item.slotId}
                            data-testid={`landing-media-card-${item.slotId}`}
                            className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs flex flex-col"
                          >
                            <div className="relative aspect-[4/3] w-full bg-slate-100 overflow-hidden">
                              {item.kind === 'video' ? (
                                <video
                                  key={item.url}
                                  src={mediaSrc}
                                  muted
                                  playsInline
                                  preload="metadata"
                                  className="h-full w-full object-cover"
                                />
                              ) : (
                                <img
                                  key={item.url}
                                  src={mediaSrc}
                                  alt={item.label}
                                  className="h-full w-full object-cover"
                                />
                              )}
                              {isUploading && (
                                <div className="absolute inset-0 bg-slate-900/50 flex flex-col items-center justify-center gap-1.5 text-white">
                                  <RefreshCw className="w-5 h-5 animate-spin" />
                                  <span className="text-[11px] font-bold">Uploading...</span>
                                </div>
                              )}
                            </div>

                            <div className="flex flex-col gap-2 p-2.5 flex-1">
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-xs font-bold text-slate-800 truncate">{item.label}</span>
                                <span
                                  className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                    item.isCustom
                                      ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                                      : 'bg-slate-100 text-slate-600 border border-slate-200'
                                  }`}
                                >
                                  {item.isCustom ? 'Custom' : 'Default'}
                                </span>
                              </div>

                              <div className="flex items-center justify-between text-[10px] text-slate-500">
                                <span>{item.kind === 'video' ? 'MP4 / WebM · max 25 MB' : 'JPG / PNG / WebP · max 5 MB'}</span>
                                {item.sizeBytes != null && (
                                  <span>
                                    {item.sizeBytes >= 1024 * 1024
                                      ? `${(item.sizeBytes / (1024 * 1024)).toFixed(1)} MB`
                                      : `${Math.max(1, Math.round(item.sizeBytes / 1024))} KB`}
                                  </span>
                                )}
                              </div>

                              {slotError && (
                                <div className="rounded-lg border border-rose-200 bg-rose-50 px-2 py-1 text-[10px] text-rose-700">
                                  {slotError}
                                </div>
                              )}

                              <div className="flex flex-wrap items-center gap-2 mt-auto pt-1">
                                <input
                                  ref={el => {
                                    landingMediaInputRefs.current[item.slotId] = el;
                                  }}
                                  type="file"
                                  accept={accept}
                                  onChange={event => void handleLandingMediaUpload(item, event)}
                                  className="hidden"
                                />
                                <button
                                  type="button"
                                  data-testid={`replace-landing-media-${item.slotId}`}
                                  disabled={isBusy}
                                  onClick={() => landingMediaInputRefs.current[item.slotId]?.click()}
                                  className="flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 px-2.5 py-1.5 text-[11px] font-bold text-white cursor-pointer"
                                >
                                  {isUploading ? (
                                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                                  ) : (
                                    <UploadCloud className="w-3.5 h-3.5" />
                                  )}
                                  {isUploading ? 'Uploading...' : 'Replace'}
                                </button>
                                {item.isCustom && (
                                  <button
                                    type="button"
                                    data-testid={`reset-landing-media-${item.slotId}`}
                                    disabled={isBusy}
                                    onClick={() => void handleLandingMediaReset(item)}
                                    className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-50 px-2.5 py-1.5 text-[11px] font-bold text-slate-700 cursor-pointer"
                                  >
                                    <Trash2 className="w-3.5 h-3.5 text-slate-500" />
                                    {isResetting ? 'Resetting...' : 'Reset to Default'}
                                  </button>
                                )}
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>
            </details>

            {/* Blocked SMS contacts */}
            <details id="blocked-contacts" className="settings-section scroll-mt-3 bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2">
                <Ban className="w-5 h-5 text-rose-600" />
                <div>
                  <h2 className="font-bold text-slate-800 text-sm">Blocked contacts &amp; numbers</h2>
                  <p className="text-[10px] text-slate-500">Automated SMS handling is suppressed only for the contact and line shown.</p>
                </div>
              </summary>
              <div className="p-3 sm:p-5">
                {blockedContacts.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4 text-center">
                    <Ban className="mx-auto mb-2 h-5 w-5 text-slate-400" />
                    <p className="text-xs font-bold text-slate-700">No blocked contacts or numbers</p>
                    <p className="mt-1 text-[10px] text-slate-500">Contacts blocked from an SMS conversation will appear here.</p>
                  </div>
                ) : (
                  <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                    {blockedContacts.map(contact => (
                      <div key={contact.id} className="flex items-center gap-3 p-3">
                        <Ban className="h-4 w-4 shrink-0 text-rose-600" />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-bold text-slate-800">{contact.customerPhone}</p>
                          <p className="text-[10px] text-slate-500">SMS</p>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleUnblockContact(contact)}
                          disabled={unblockingContactId === contact.id}
                          aria-label={`Unblock ${contact.customerPhone}`}
                          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-[10px] font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                        >
                          {unblockingContactId === contact.id ? 'Unblocking...' : 'Unblock'}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </details>

            {/* Bulk SMS */}
            <details
              id="bulk-sms"
              name="settings-sections"
              onToggle={(event) => {
                if (event.currentTarget.open) {
                  void loadBulkSmsCampaigns(true);
                  void loadBulkSmsOptOuts();
                }
              }}
              className="settings-section scroll-mt-3 bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden"
            >
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2">
                <Send className="w-5 h-5 text-indigo-600" />
                <div>
                  <h2 className="font-bold text-slate-800 text-sm">Bulk SMS</h2>
                  <p className="text-[10px] text-slate-500">Queue rate-limited, scheduled, opt-out-aware bulk SMS campaigns from SMS.</p>
                </div>
              </summary>
              <div className="p-3 sm:p-5 flex flex-col gap-5">
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[10px] leading-relaxed text-amber-800">
                  Messages are sent from SMS. Only send to people who have consented to receive SMS. Duplicates and opted-out or blocked numbers are skipped automatically.
                </div>

                {/* Export & Filter Messages */}
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 flex flex-col gap-3">
                  <div>
                    <div className="text-[11px] font-bold text-slate-700">Export &amp; Filter Messages</div>
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      Filter message history by date and keywords to preview clean recipients or download a CSV export.
                    </p>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      From date
                      <input
                        type="date"
                        value={audienceStartDate}
                        onChange={(event) => setAudienceStartDate(event.target.value)}
                        disabled={previewingAudience || exportingMessages}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>
                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      To date
                      <input
                        type="date"
                        value={audienceEndDate}
                        onChange={(event) => setAudienceEndDate(event.target.value)}
                        disabled={previewingAudience || exportingMessages}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>
                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Sort
                      <select
                        value={audienceSortOrder}
                        onChange={(event) => setAudienceSortOrder(event.target.value === 'asc' ? 'asc' : 'desc')}
                        disabled={previewingAudience || exportingMessages}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      >
                        <option value="desc">Newest first</option>
                        <option value="asc">Oldest first</option>
                      </select>
                    </label>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Include keywords (comma-separated)
                      <input
                        type="text"
                        value={audienceIncludeKeywords}
                        onChange={(event) => setAudienceIncludeKeywords(event.target.value)}
                        disabled={previewingAudience || exportingMessages}
                        placeholder="e.g. booking, appointment, Tuesday"
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>
                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Exclude keywords (comma-separated)
                      <input
                        type="text"
                        value={audienceExcludeKeywords}
                        onChange={(event) => setAudienceExcludeKeywords(event.target.value)}
                        disabled={previewingAudience || exportingMessages}
                        placeholder="e.g. stop, cancel, wrong number"
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={previewingAudience}
                      onClick={handlePreviewBulkSmsAudience}
                      className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-[10px] font-bold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                    >
                      {previewingAudience ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                      {previewingAudience ? 'Previewing…' : 'Preview & Clean Numbers'}
                    </button>

                    <button
                      type="button"
                      disabled={audienceRecipients.length === 0}
                      onClick={handleTransferAudienceToBulkSms}
                      className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-[10px] font-bold text-emerald-800 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      Transfer to Bulk SMS ({audienceRecipients.length})
                    </button>

                    <button
                      type="button"
                      disabled={exportingMessages}
                      onClick={handleExportMessages}
                      className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-indigo-200 bg-white px-3 py-2 text-[10px] font-bold text-indigo-700 hover:bg-indigo-50 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                    >
                      {exportingMessages ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                      {exportingMessages ? 'Exporting…' : 'Download CSV'}
                    </button>
                  </div>

                  {audiencePreview && (
                    <div className="flex flex-col gap-2 rounded-lg border border-slate-200 bg-white p-3">
                      <div className="flex flex-wrap items-center gap-2 text-[10px]">
                        <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 font-bold text-emerald-800">
                          {audienceRecipients.length} ready ({audiencePreview.totalCleanRecipients} clean)
                        </span>
                        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-semibold text-slate-700">
                          {audiencePreview.totalMatchedMessages} matched messages
                        </span>
                        <span className="rounded-full bg-amber-100 px-2.5 py-0.5 font-semibold text-amber-800">
                          {audiencePreview.excludedOptedOut} opted out
                        </span>
                        <span className="rounded-full bg-rose-100 px-2.5 py-0.5 font-semibold text-rose-800">
                          {audiencePreview.excludedBlocked} blocked
                        </span>
                        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-semibold text-slate-600">
                          {audiencePreview.excludedInvalid} invalid
                        </span>
                      </div>

                      {audienceRecipients.length === 0 ? (
                        <p className="text-[10px] text-slate-500">No clean recipients match the current filters.</p>
                      ) : (
                        <div className="max-h-60 overflow-y-auto divide-y divide-slate-100 rounded border border-slate-200">
                          {audienceRecipients.map((recipient) => (
                            <div
                              key={recipient.phone}
                              className="flex items-start justify-between gap-3 px-2.5 py-2 text-[10px]"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="font-mono font-bold text-slate-800">{recipient.phone}</span>
                                  <span className="text-slate-500">
                                    {recipient.messageCount} msg{recipient.messageCount === 1 ? '' : 's'}
                                  </span>
                                  <span className="text-slate-400">
                                    Last: {formatHobartDateTime(recipient.lastMessageAt)}
                                  </span>
                                </div>
                                {recipient.sampleText && (
                                  <p className="mt-0.5 truncate text-slate-500">{recipient.sampleText}</p>
                                )}
                              </div>
                              <button
                                type="button"
                                onClick={() => handleRemovePreviewRecipient(recipient.phone)}
                                className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-1 text-[10px] font-semibold text-rose-600 hover:bg-rose-50 cursor-pointer shrink-0"
                              >
                                <X className="w-3 h-3" />
                                Remove
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>

                <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                  Mobile numbers
                  <textarea
                    value={bulkSmsRecipients}
                    onChange={(event) => {
                      setBulkSmsRecipients(event.target.value);
                      setBulkSmsRequestId(null);
                    }}
                    disabled={sendingBulkSms}
                    rows={6}
                    placeholder={'0412 345 678\n0412 345 679\n+61 412 345 680'}
                    className="rounded border border-slate-300 bg-slate-50 p-2 text-xs font-mono font-normal disabled:opacity-50"
                  />
                  <span className="font-normal text-slate-500">
                    {bulkSmsRecipientCount} recipient{bulkSmsRecipientCount === 1 ? '' : 's'} detected. Use one number per line, or separate numbers with commas.
                  </span>
                </label>

                <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                  Generic message
                  <textarea
                    value={bulkSmsMessage}
                    onChange={(event) => {
                      setBulkSmsMessage(event.target.value);
                      setBulkSmsRequestId(null);
                    }}
                    disabled={sendingBulkSms}
                    maxLength={1600}
                    rows={5}
                    placeholder="Write the message every recipient should receive."
                    className="rounded border border-slate-300 bg-slate-50 p-2 text-xs font-normal disabled:opacity-50"
                  />
                  <div className="flex items-center justify-between text-[10px] font-normal">
                    <span className="text-slate-500">
                      {bulkSmsNeedsFooter ? 'Includes +23 chars for "Reply STOP to opt out" footer.' : ''}
                    </span>
                    <span className={bulkSmsRenderedCharCount > 1600 ? 'font-semibold text-rose-600' : 'text-slate-500'}>
                      {bulkSmsRenderedCharCount}/1600
                    </span>
                  </div>
                </label>

                {/* Campaign Options */}
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 flex flex-col gap-3">
                  <div className="text-[11px] font-bold text-slate-700">Campaign delivery &amp; compliance options</div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Messages per minute (1–30)
                      <input
                        type="number"
                        min={1}
                        max={30}
                        value={bulkSmsRatePerMinute}
                        onChange={(event) => {
                          setBulkSmsRatePerMinute(Number(event.target.value));
                          setBulkSmsRequestId(null);
                        }}
                        disabled={sendingBulkSms}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>

                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Scheduled start (Hobart local time)
                      <input
                        type="datetime-local"
                        value={bulkSmsScheduledStartAt}
                        onChange={(event) => {
                          setBulkSmsScheduledStartAt(event.target.value);
                          setBulkSmsRequestId(null);
                        }}
                        disabled={sendingBulkSms}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>

                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Daily sending window From
                      <input
                        type="time"
                        value={bulkSmsWindowStart}
                        onChange={(event) => {
                          setBulkSmsWindowStart(event.target.value);
                          setBulkSmsRequestId(null);
                        }}
                        disabled={sendingBulkSms}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>

                    <label className="flex flex-col gap-1 text-[10px] font-bold text-slate-600">
                      Daily sending window Until
                      <input
                        type="time"
                        value={bulkSmsWindowEnd}
                        onChange={(event) => {
                          setBulkSmsWindowEnd(event.target.value);
                          setBulkSmsRequestId(null);
                        }}
                        disabled={sendingBulkSms}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-normal disabled:opacity-50"
                      />
                    </label>
                  </div>
                  <p className="text-[10px] text-slate-500">
                    Optional daily window (e.g. 09:00 to 16:00 Hobart time): sending pauses automatically outside this daily window and resumes when the window opens next.
                  </p>

                  <div className="flex flex-col sm:flex-row gap-3 pt-1">
                    <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={bulkSmsIncludeOptOutFooter}
                        onChange={(event) => {
                          setBulkSmsIncludeOptOutFooter(event.target.checked);
                          setBulkSmsRequestId(null);
                        }}
                        disabled={sendingBulkSms}
                        className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                      />
                      <span>Append &quot;Reply STOP to opt out&quot; footer</span>
                    </label>

                    <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={bulkSmsHideFromThread}
                        onChange={(event) => {
                          setBulkSmsHideFromThread(event.target.checked);
                          setBulkSmsRequestId(null);
                        }}
                        disabled={sendingBulkSms}
                        className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                      />
                      <span>Keep bulk messages out of inbox threads</span>
                    </label>
                  </div>
                </div>

                <div className="flex flex-col gap-2 border-t border-slate-100 pt-3 sm:flex-row sm:items-center sm:justify-between">
                  <p className="text-[10px] text-slate-500">You will be asked to confirm the line, recipient count, rate, and message before queueing.</p>
                  <button
                    type="button"
                    onClick={() => void handleBulkSms()}
                    disabled={sendingBulkSms || bulkSmsRecipientCount === 0 || !bulkSmsMessage.trim() || bulkSmsRenderedCharCount > 1600}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-bold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                  >
                    {sendingBulkSms ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                    {sendingBulkSms ? 'Queueing…' : `Queue campaign (${bulkSmsRecipientCount || 0})`}
                  </button>
                </div>

                {bulkSmsResult && (
                  <div className={`rounded-lg border p-3 text-xs ${bulkSmsResult.failedCount > 0 ? 'border-amber-200 bg-amber-50 text-amber-900' : 'border-emerald-200 bg-emerald-50 text-emerald-900'}`}>
                    <p className="font-bold">
                      Campaign {bulkSmsResult.status.replace('_', ' ')}: {bulkSmsResult.sentCount} sent / {bulkSmsResult.totalRecipients} total
                      {bulkSmsResult.skippedCount > 0 ? `, ${bulkSmsResult.skippedCount} skipped` : ''}
                      {bulkSmsResult.failedCount > 0 ? `, ${bulkSmsResult.failedCount} failed` : ''}.
                    </p>
                  </div>
                )}

                {/* Campaigns Section */}
                <div className="border-t border-slate-200 pt-4 flex flex-col gap-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                        <Clock className="w-3.5 h-3.5 text-indigo-600" />
                        Campaigns
                        {hasActiveBulkSmsCampaigns && (
                          <span className="text-[10px] font-normal text-indigo-600">(auto-refreshing every 4s)</span>
                        )}
                      </h3>
                      <p className="text-[10px] text-slate-500">Monitor progress, pause/resume, cancel, or retry failed recipients.</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void loadBulkSmsCampaigns()}
                      disabled={loadingBulkSmsCampaigns}
                      className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                    >
                      <RefreshCw className={`w-3 h-3 ${loadingBulkSmsCampaigns ? 'animate-spin' : ''}`} />
                      Refresh
                    </button>
                  </div>

                  {loadingBulkSmsCampaigns && bulkSmsCampaigns.length === 0 ? (
                    <div className="text-xs text-slate-500 py-3">Loading campaigns…</div>
                  ) : bulkSmsCampaigns.length === 0 ? (
                    <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-3 text-xs text-slate-500">
                      No bulk SMS campaigns yet.
                    </div>
                  ) : (
                    <div className="flex flex-col gap-2.5">
                      {bulkSmsCampaigns.map((campaign) => {
                        const badge = getBulkSmsStatusBadge(campaign.status);
                        const isActionBusy = campaignActionId === campaign.id;
                        const canPause =
                          campaign.status === 'scheduled' ||
                          campaign.status === 'running' ||
                          campaign.status === 'waiting_window';
                        const canResume = campaign.status === 'paused';
                        const canCancel =
                          campaign.status === 'scheduled' ||
                          campaign.status === 'running' ||
                          campaign.status === 'waiting_window' ||
                          campaign.status === 'paused';
                        const canRetryFailed =
                          campaign.failedCount > 0 &&
                          campaign.status !== 'scheduled' &&
                          campaign.status !== 'running' &&
                          campaign.status !== 'waiting_window';
                        const isFailedExpanded = Boolean(expandedFailedCampaignIds[campaign.id]);
                        const failedRecipients = failedRecipientsByCampaign[campaign.id] || [];
                        const isLoadingFailed = Boolean(loadingFailedCampaignIds[campaign.id]);

                        return (
                          <div key={campaign.id} className="rounded-lg border border-slate-200 bg-slate-50/50 p-3 flex flex-col gap-2">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold ${badge.className}`}>
                                  {badge.label}
                                </span>
                                <span className="text-[11px] font-semibold text-slate-700">
                                  {campaign.sentCount} / {campaign.totalRecipients} sent
                                </span>
                                {campaign.failedCount > 0 && (
                                  <span className="text-[11px] font-semibold text-rose-600">
                                    {campaign.failedCount} failed
                                  </span>
                                )}
                                {campaign.skippedCount > 0 && (
                                  <span className="text-[11px] text-slate-500">
                                    {campaign.skippedCount} skipped
                                  </span>
                                )}
                                <span className="text-[10px] text-slate-500">
                                  • {campaign.ratePerMinute}/min
                                </span>
                              </div>

                              <div className="flex flex-wrap items-center gap-1.5">
                                {canPause && (
                                  <button
                                    type="button"
                                    disabled={isActionBusy}
                                    onClick={() => void handleCampaignAction(campaign.id, 'pause')}
                                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[10px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50 cursor-pointer"
                                  >
                                    <Pause className="w-3 h-3" /> Pause
                                  </button>
                                )}
                                {canResume && (
                                  <button
                                    type="button"
                                    disabled={isActionBusy}
                                    onClick={() => void handleCampaignAction(campaign.id, 'resume')}
                                    className="inline-flex items-center gap-1 rounded border border-indigo-300 bg-indigo-50 px-2 py-1 text-[10px] font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-50 cursor-pointer"
                                  >
                                    <Play className="w-3 h-3" /> Resume
                                  </button>
                                )}
                                {canCancel && (
                                  <button
                                    type="button"
                                    disabled={isActionBusy}
                                    onClick={() => void handleCampaignAction(campaign.id, 'cancel')}
                                    className="inline-flex items-center gap-1 rounded border border-rose-200 bg-rose-50 px-2 py-1 text-[10px] font-semibold text-rose-700 hover:bg-rose-100 disabled:opacity-50 cursor-pointer"
                                  >
                                    <XCircle className="w-3 h-3" /> Cancel
                                  </button>
                                )}
                                {canRetryFailed && (
                                  <button
                                    type="button"
                                    disabled={isActionBusy}
                                    onClick={() => void handleCampaignAction(campaign.id, 'retry-failed')}
                                    className="inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-[10px] font-semibold text-amber-800 hover:bg-amber-100 disabled:opacity-50 cursor-pointer"
                                  >
                                    <RotateCcw className="w-3 h-3" /> Retry failed
                                  </button>
                                )}
                              </div>
                            </div>

                            <p className="text-xs text-slate-700 bg-white rounded border border-slate-200 px-2.5 py-1.5 whitespace-pre-wrap break-words">
                              {campaign.message.length > 180 ? `${campaign.message.slice(0, 180)}…` : campaign.message}
                            </p>

                            <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-slate-500">
                              <span>Created: {formatHobartDateTime(campaign.createdAt)}</span>
                              {campaign.scheduledStartAt && (
                                <span>Scheduled start: {formatHobartDateTime(campaign.scheduledStartAt)}</span>
                              )}
                              {campaign.windowStartTime && campaign.windowEndTime && (
                                <span>Window: {campaign.windowStartTime}–{campaign.windowEndTime} Hobart</span>
                              )}
                              {campaign.nextSendAt && (
                                <span>Next send: {formatHobartDateTime(campaign.nextSendAt)}</span>
                              )}
                              <span>{campaign.hideFromThread ? 'Hidden from inbox' : 'Shown in inbox'}</span>
                            </div>

                            {campaign.failedCount > 0 && (
                              <div className="pt-1">
                                <button
                                  type="button"
                                  onClick={() => void handleToggleFailedRecipients(campaign.id)}
                                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-rose-700 hover:text-rose-800 cursor-pointer"
                                >
                                  {isFailedExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                                  {isFailedExpanded ? 'Hide failed recipients' : `View ${campaign.failedCount} failed recipient${campaign.failedCount === 1 ? '' : 's'}`}
                                </button>
                                {isFailedExpanded && (
                                  <div className="mt-2 rounded border border-rose-200 bg-rose-50/70 p-2">
                                    {isLoadingFailed ? (
                                      <p className="text-[11px] text-rose-700">Loading failed recipients…</p>
                                    ) : failedRecipients.length === 0 ? (
                                      <p className="text-[11px] text-slate-600">No failed recipients found.</p>
                                    ) : (
                                      <ul className="space-y-1 text-[11px] text-rose-900">
                                        {failedRecipients.map((recipient) => (
                                          <li key={recipient.id} className="font-mono text-[10px]">
                                            <span className="font-bold">{recipient.customerPhone}</span>: {recipient.error || 'Delivery failed.'}
                                          </li>
                                        ))}
                                      </ul>
                                    )}
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Opted-Out Numbers Panel */}
                <div className="border-t border-slate-200 pt-4 flex flex-col gap-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                        <Ban className="w-3.5 h-3.5 text-rose-600" />
                        Opted-Out Numbers ({bulkSmsOptOuts.length})
                      </h3>
                      <p className="text-[10px] text-slate-500">Numbers opted out via STOP reply or added manually are automatically skipped in bulk campaigns.</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void loadBulkSmsOptOuts()}
                      disabled={loadingBulkSmsOptOuts}
                      className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                    >
                      <RefreshCw className={`w-3 h-3 ${loadingBulkSmsOptOuts ? 'animate-spin' : ''}`} />
                      Refresh
                    </button>
                  </div>

                  <div className="flex flex-col sm:flex-row gap-2">
                    <input
                      type="text"
                      value={newOptOutPhone}
                      onChange={(event) => setNewOptOutPhone(event.target.value)}
                      placeholder="Mobile number (e.g. 0412 345 678)"
                      disabled={addingOptOut}
                      className="flex-1 rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs font-mono disabled:opacity-50"
                    />
                    <input
                      type="text"
                      value={newOptOutReason}
                      onChange={(event) => setNewOptOutReason(event.target.value)}
                      placeholder="Optional reason"
                      disabled={addingOptOut}
                      className="flex-1 rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs disabled:opacity-50"
                    />
                    <button
                      type="button"
                      onClick={() => void handleAddOptOut()}
                      disabled={addingOptOut || !newOptOutPhone.trim()}
                      className="inline-flex items-center justify-center gap-1 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-bold text-white hover:bg-slate-900 disabled:opacity-50 cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      {addingOptOut ? 'Adding…' : 'Add opt-out'}
                    </button>
                  </div>

                  {loadingBulkSmsOptOuts && bulkSmsOptOuts.length === 0 ? (
                    <div className="text-xs text-slate-500">Loading opted-out numbers…</div>
                  ) : bulkSmsOptOuts.length === 0 ? (
                    <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-3 text-xs text-slate-500">
                      No opted-out numbers recorded.
                    </div>
                  ) : (
                    <div className="max-h-60 overflow-y-auto rounded-lg border border-slate-200 divide-y divide-slate-100">
                      {bulkSmsOptOuts.map((item) => (
                        <div key={item.id} className="flex items-center justify-between gap-2 px-3 py-2 text-xs bg-white">
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
                            <span className="font-mono font-bold text-slate-800">{item.customerPhone}</span>
                            <span className="text-[10px] rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">{item.source}</span>
                            <span className="text-[10px] text-slate-500">{formatHobartDateTime(item.optedOutAt)}</span>
                            {item.triggerText && (
                              <span className="text-[10px] text-slate-500 italic">&ldquo;{item.triggerText}&rdquo;</span>
                            )}
                          </div>
                          <button
                            type="button"
                            onClick={() => void handleRemoveOptOut(item.customerPhone, item.smsAccountKey)}
                            disabled={removingOptOutPhone === item.customerPhone}
                            className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-1 text-[10px] font-semibold text-rose-600 hover:bg-rose-50 disabled:opacity-50 cursor-pointer"
                          >
                            <Trash2 className="w-3 h-3" />
                            Remove
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </details>

            {/* OpenAI Configuration Section */}
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2">
                <Cpu className="w-5 h-5 text-indigo-600" />
                <h2 className="font-bold text-slate-800 text-sm">OpenAI Agent & Prompt Configuration</h2>
              </summary>
              <form onSubmit={handleSaveSettings} className="p-3 sm:p-5 flex flex-col gap-4">
                
                {/* API Key */}
                <div className="flex flex-col gap-1.5">
                  <label className="text-xs font-bold text-slate-700 flex items-center gap-1.5">
                    <Key className="w-3.5 h-3.5 text-slate-400" /> OpenAI API Key
                  </label>
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder="sk-..."
                    className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:bg-white"
                  />
                  <p className="text-[10px] text-slate-400">Values are masked by default. Updates write to backend .env variables.</p>
                </div>


                {/* System Prompt */}
                <div className="flex flex-col gap-1.5">
                  <label className="text-xs font-bold text-slate-700 flex items-center gap-1.5">
                    <Terminal className="w-3.5 h-3.5 text-slate-400" /> System Instruction Prompt
                  </label>
                  <textarea
                    value={systemPrompt}
                    onFocus={rememberVariableTarget(setSystemPrompt)}
                    onChange={(e) => setSystemPrompt(e.target.value)}
                    rows={8}
                    className="w-full text-xs font-mono bg-slate-900 text-slate-200 border border-slate-805 rounded-lg p-3 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                  <p className="text-[10px] text-slate-400">Defines constraints, timezone rules, persona, and response formatting. Business variable tokens can be used here.</p>
                </div>

                {/* User Prompt */}
                <div className="flex flex-col gap-1.5">
                  <label className="text-xs font-bold text-slate-700 flex items-center gap-1.5">
                    <FileText className="w-3.5 h-3.5 text-slate-400" /> User Template Prompt
                  </label>
                  <textarea
                    value={userPrompt}
                    onFocus={rememberVariableTarget(setUserPrompt)}
                    onChange={(e) => setUserPrompt(e.target.value)}
                    rows={4}
                    className="w-full text-xs font-mono bg-slate-900 text-slate-200 border border-slate-805 rounded-lg p-3 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                  <p className="text-[10px] text-slate-400">Keep the live injection tokens <code className="bg-slate-200 text-slate-750 px-1 rounded font-bold">{"{message}"}</code>, <code className="bg-slate-200 text-slate-750 px-1 rounded font-bold">{"{knowledge}"}</code>, and <code className="bg-slate-200 text-slate-750 px-1 rounded font-bold">{"{slots}"}</code>. Business variable tokens are also supported.</p>
                </div>

                <div className="pt-2 border-t border-slate-100 flex justify-end">
                  <button
                    type="submit"
                    disabled={savingSettings}
                    className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs px-4 py-2 rounded-lg font-bold shadow-sm transition-all cursor-pointer disabled:opacity-50 border border-transparent font-sans"
                  >
                    {savingSettings ? 'Saving Configurations...' : 'Save Configurations'}
                  </button>
                </div>

              </form>
            </details>

            {/* Local RAG Section */}
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2">
                <FileText className="w-5 h-5 text-indigo-600" />
                <div>
                  <h2 className="font-bold text-slate-800 text-sm">Learned Material &amp; Knowledge Documents</h2>
                  <p className="text-[10px] text-slate-500 mt-0.5">Teach a situation directly or manage the underlying Local RAG files.</p>
                </div>
              </summary>
              <div className="p-3 sm:p-5 flex flex-col gap-5">

                <form onSubmit={handleCreateLearning} className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4 flex flex-col gap-3">
                  <div className="flex items-start gap-2.5">
                    <div className="mt-0.5 h-8 w-8 rounded-lg bg-indigo-100 text-indigo-700 flex items-center justify-center shrink-0">
                      <BookOpen className="w-4 h-4" />
                    </div>
                    <div>
                      <h3 className="text-xs font-bold text-indigo-950">Add learned guidance</h3>
                      <p className="text-[10px] leading-relaxed text-indigo-800 mt-0.5">
                        Write rough notes in your own words. The AI will turn them into a reusable instruction and only add an example reply when your notes actually provide wording.
                      </p>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3">
                    <div className="flex flex-col gap-1.5">
                      <label htmlFor="learning-topic" className="text-[10px] font-bold uppercase tracking-wider text-slate-600">Topic or situation</label>
                      <input
                        id="learning-topic"
                        value={learningTopic}
                        onChange={(event) => setLearningTopic(event.target.value)}
                        maxLength={500}
                        placeholder="e.g. Customer asks to change their existing booking time"
                        className="w-full rounded-lg border border-slate-300 bg-white p-2.5 text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                    <div className="flex flex-col gap-1.5">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-slate-600">This learning applies to every customer conversation.</p>
                      <p className="text-[9px] text-slate-500">Service, pricing, identity, page-link, or referral information must be saved to its own line, never shared.</p>
                    </div>
                    <div className="flex flex-col gap-1.5">
                      <label htmlFor="learning-guidance" className="text-[10px] font-bold uppercase tracking-wider text-slate-600">What should the AI do or say?</label>
                      <textarea
                        id="learning-guidance"
                        value={learningGuidance}
                        onChange={(event) => setLearningGuidance(event.target.value)}
                        rows={5}
                        maxLength={6000}
                        placeholder="Describe the action, rule, or suggested wording. It can be messy; the AI will structure it without adding new facts."
                        className="w-full resize-y rounded-lg border border-slate-300 bg-white p-2.5 text-xs leading-relaxed text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      <p className="text-[9px] text-slate-500">Procedures and policies are saved as instructions. Exact wording is saved as an example only when you supply it.</p>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-3 border-t border-indigo-100 pt-3">
                    <span className="text-[9px] font-semibold text-indigo-700">Nothing is saved if the AI cannot structure it safely.</span>
                    <button
                      type="submit"
                      disabled={savingLearning || !learningTopic.trim() || !learningGuidance.trim()}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-transparent bg-indigo-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer shrink-0"
                    >
                      {savingLearning ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
                      {savingLearning ? 'Structuring...' : 'Add to review queue'}
                    </button>
                  </div>

                  {lastSavedLearning && (
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-[10px] text-emerald-950">
                      <div className="flex items-center gap-1.5 font-bold mb-1.5">
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" /> Last learning added
                      </div>
                      <p><strong>Topic:</strong> {lastSavedLearning.topic}</p>
                      <p className="mt-1"><strong>Applies when:</strong> {lastSavedLearning.applies_when}</p>
                      <p className="mt-1"><strong>Instruction:</strong> {lastSavedLearning.instruction}</p>
                      {lastSavedLearning.example_reply && (
                        <p className="mt-1"><strong>Example reply:</strong> {lastSavedLearning.example_reply}</p>
                      )}
                    </div>
                  )}
                </form>

                <section className="rounded-xl border border-violet-200 bg-violet-50/40 p-4" aria-labelledby="knowledge-curator-heading">
                  {(() => {
                    const latest = knowledgeCurator.runs[0];
                    const unresolved = knowledgeCurator.proposals.filter(item => item.status === 'proposed' || item.status === 'accepted');
                    const decisions = unresolved.filter(item => ['owner_answer_required', 'incompatible_active_records', 'apparently_superseded', 'branched_supersession'].includes(item.finding_type));
                    const decision = decisions.find(item => item.status === 'proposed');
                    const dynamicClaims = unresolved.filter(item => item.finding_type === 'literal_dynamic_authority');
                    const duplicates = unresolved.filter(item => item.finding_type === 'exact_duplicate');
                    const privateItems = unresolved.filter(item => item.finding_type === 'owner_answer_required');
                    const manualItems = unresolved.filter(item => !['owner_answer_required', 'incompatible_active_records', 'apparently_superseded', 'branched_supersession', 'literal_dynamic_authority', 'exact_duplicate', 'invalid_metadata'].includes(item.finding_type));
                    const needsAttention = unresolved.length > 0;
                    const busy = decision && updatingCuratorProposalId === decision.id;
                    return <>
                      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                        <div>
                          <h3 id="knowledge-curator-heading" className="text-sm font-bold text-violet-950">Knowledge health: {needsAttention ? 'Needs attention' : 'Good'}</h3>
                          <p className="mt-1 max-w-2xl text-[11px] leading-relaxed text-violet-800">Check and organise knowledge keeps customer replies safe. It can tidy proven technical labels, but it never turns on, replaces, or removes an answer.</p>
                        </div>
                        <button type="button" onClick={handleRunKnowledgeAudit} disabled={runningKnowledgeAudit} className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-violet-700 px-3 py-2 text-[11px] font-bold text-white hover:bg-violet-800 disabled:opacity-50">
                          <RefreshCw className={`h-3.5 w-3.5 ${runningKnowledgeAudit ? 'animate-spin' : ''}`} />
                          {runningKnowledgeAudit ? 'Checking…' : 'Check and organise knowledge'}
                        </button>
                      </div>

                      {latest ? <div className="mt-3 grid gap-2 text-[11px] sm:grid-cols-2 lg:grid-cols-4">
                        <div className="rounded-lg border border-violet-100 bg-white p-2"><strong>Safe repairs</strong><br />{latest.safe_repairs_completed ? `We safely repaired ${latest.safe_repairs_completed} older record${latest.safe_repairs_completed === 1 ? '' : 's'}.` : 'Nothing needed repair.'}</div>
                        <div className="rounded-lg border border-violet-100 bg-white p-2"><strong>Decisions</strong><br />{decisions.length ? `We need your answer to ${decisions.length} business question${decisions.length === 1 ? '' : 's'}.` : 'No business decisions needed.'}</div>
                        <div className="rounded-lg border border-violet-100 bg-white p-2"><strong>Private information</strong><br />{privateItems.length ? `${privateItems.length} item${privateItems.length === 1 ? '' : 's'} kept out of customer replies.` : 'Nothing is waiting privately.'}</div>
                        <div className="rounded-lg border border-violet-100 bg-white p-2"><strong>Last checked</strong><br />{new Date(latest.completed_at).toLocaleString()}<br /><span className={latest.error_code ? 'text-amber-700' : 'text-emerald-700'}>AI helper: {latest.error_code ? latest.message : 'Ready'}</span></div>
                      </div> : <p className="mt-3 text-[11px] text-violet-700">No check has been run yet. Checks run only when you choose the button.</p>}

                      {latest?.safe_repairs_completed ? <p className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-[11px] text-emerald-900">{latest.safe_repairs_completed} older record{latest.safe_repairs_completed === 1 ? ' was' : 's were'} missing technical labels. They were repaired without changing what the agent knows or when it uses it.</p> : null}

                      {decision ? <article className="mt-3 rounded-lg border border-violet-200 bg-white p-3 text-[11px]">
                        <p className="font-bold text-violet-950">Business decision {decisions.indexOf(decision) + 1} of {decisions.length}</p>
                        <p className="mt-2 font-semibold text-slate-800">{decision.owner_questions[0] || 'We need a business decision before changing any customer guidance.'}</p>
                        <p className="mt-2 text-slate-650">{decision.finding_type === 'owner_answer_required' ? 'This information is private today. Clarification is needed because only you can decide whether customers should receive it.' : 'The customer could receive different answers. Clarification is needed because the system cannot safely choose a business rule.'}</p>
                        <p className="mt-2 text-slate-650">This affects the relevant customer service line only. Any answer you choose becomes a pending review suggestion, never a live change.</p>
                        <div className="mt-3 flex flex-wrap gap-2">
                          {decision.finding_type === 'incompatible_active_records' && <button type="button" onClick={() => handleCuratorProposal(decision, 'create_merged_draft')} disabled={busy || decision.actionable === false} className="rounded border border-violet-300 bg-violet-50 px-2 py-1 font-bold text-violet-900 disabled:opacity-50">Use this answer</button>}
                          {decision.finding_type === 'incompatible_active_records' && <button type="button" onClick={() => handleCuratorProposal(decision, 'keep_all_examples')} disabled={busy || decision.actionable === false} className="rounded border border-slate-300 px-2 py-1 font-bold text-slate-700 disabled:opacity-50">Keep both because they apply differently</button>}
                          {decision.finding_type === 'owner_answer_required' && <button type="button" onClick={() => handleCuratorProposal(decision, 'needs_manual_investigation')} disabled={busy || decision.actionable === false} className="rounded border border-slate-300 px-2 py-1 font-bold text-slate-700 disabled:opacity-50">Keep private</button>}
                          <button type="button" onClick={() => handleCuratorProposal(decision, 'needs_manual_investigation')} disabled={busy || decision.actionable === false} className="rounded border border-amber-300 px-2 py-1 font-bold text-amber-800 disabled:opacity-50">Edit the answer</button>
                          <button type="button" onClick={() => handleCuratorProposal(decision, 'dismiss_for_now')} disabled={busy || decision.actionable === false} className="rounded border border-slate-300 px-2 py-1 font-bold text-slate-700 disabled:opacity-50">Ask me later</button>
                        </div>
                      </article> : needsAttention ? <p className="mt-3 rounded-lg border border-dashed border-violet-200 bg-white/70 p-3 text-[11px] text-slate-600">There are no business questions waiting. Review the short summaries below when you are ready.</p> : null}

                      <div className="mt-3 grid gap-2 text-[11px] sm:grid-cols-2">
                        <div className="rounded-lg border border-amber-200 bg-white p-3"><strong>Potentially outdated prices or times</strong><br />{dynamicClaims.length ? `${dynamicClaims.length} item${dynamicClaims.length === 1 ? '' : 's'} should use Settings or the live calendar instead.` : 'None found.'}{dynamicClaims.map(item => <p key={item.id} className="mt-2 text-slate-650"><strong>Saved guidance:</strong> {item.evidence.trigger_excerpt ? `“${item.evidence.trigger_excerpt}”` : 'A specific price, duration, date, time, or available slot.'} It should be replaced by the current source before a customer reply.</p>)}</div>
                        <div className="rounded-lg border border-slate-200 bg-white p-3"><strong>Duplicates</strong><br />{duplicates.length ? `${duplicates.length} possible duplicate${duplicates.length === 1 ? '' : 's'} will stay unchanged until reviewed.` : 'None found.'}</div>
                        <div className="rounded-lg border border-slate-200 bg-white p-3"><strong>Private or uncertain information</strong><br />{privateItems.length ? `${privateItems.length} item${privateItems.length === 1 ? '' : 's'} kept private.` : 'None found.'}</div>
                        <div className="rounded-lg border border-slate-200 bg-white p-3"><strong>Manual investigation</strong><br />{manualItems.length ? `${manualItems.length} item${manualItems.length === 1 ? '' : 's'} need support review.` : 'None needed.'}</div>
                      </div>

                      <details className="mt-3 rounded-lg border border-slate-200 bg-white p-3 text-[10px] text-slate-600"><summary className="cursor-pointer font-bold text-slate-800">Technical details for support</summary><p className="mt-2">The owner view intentionally hides internal identifiers and validation data. Current check: {latest?.finding_count ?? 0} findings, {latest?.created_proposals ?? 0} new review proposals, AI status {latest?.ai_helper_status || 'not checked'}.</p>{unresolved.map(item => <p key={item.id} className="mt-1 break-all">{item.id} · {item.finding_type} · {item.records.map(record => `${record.id} r${record.revision}`).join(', ')} · {item.reason_codes.join(', ')}</p>)}</details>
                    </>;
                  })()}
                </section>

                <div className="rounded-xl border border-slate-200 bg-white">
                  <div className="border-b border-slate-200 px-3 py-2.5">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h3 className="text-xs font-bold text-slate-800">Learning review queue</h3>
                        <p className="mt-0.5 text-[10px] text-slate-500">New or edited material stays here until you approve it. Scope defaults to the line it came from.</p>
                      </div>
                      <div className="flex shrink-0 flex-col gap-1">
                        <button type="button" onClick={handleApproveSelectedLearnings} disabled={approvingPendingLearnings || !learnedEntries.some(entry => selectedLearnedIds.has(entry.id) && entry.review_status !== 'approved')} className="rounded border border-emerald-200 bg-white px-2 py-1.5 text-[10px] font-bold text-emerald-800 hover:bg-emerald-50 disabled:opacity-50">Approve selected{selectedLearnedIds.size ? ` (${selectedLearnedIds.size})` : ''}</button>
                        <button type="button" onClick={handleApprovePendingLearnings} disabled={approvingPendingLearnings || !learnedEntries.some(entry => entry.review_status !== 'approved')} className="rounded border border-emerald-300 bg-emerald-50 px-2 py-1.5 text-[10px] font-bold text-emerald-800 hover:bg-emerald-100 disabled:opacity-50">{approvingPendingLearnings ? 'Approving...' : 'Approve all pending'}</button>
                        <button type="button" onClick={handleRedraftPendingLearnings} disabled={redraftingPendingLearnings} className="rounded border border-indigo-300 bg-indigo-50 px-2 py-1.5 text-[10px] font-bold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50">{redraftingPendingLearnings ? 'Redrafting...' : 'Redraft all pending'}</button>
                        <button type="button" onClick={handleMoveAllLearningsToReview} className="rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-[10px] font-bold text-amber-800 hover:bg-amber-100">Move all to review</button>
                      </div>
                    </div>
                  </div>
                  <div className="max-h-[420px] overflow-y-auto">
                    {(() => {
                      const pendingEntries = learnedEntries.filter(entry => entry.review_status !== 'approved');
                      const activeEntries = learnedEntries.filter(entry => entry.review_status === 'approved' && Boolean(entry.retrieval_enabled));
                      const archivedEntries = learnedEntries.filter(entry => entry.review_status === 'approved' && !entry.retrieval_enabled);

                      const renderLearnedEntryRow = (entry: LearnedInformationEntry, section: 'pending' | 'active' | 'archived') => (
                        <div key={entry.id} className="p-3">
                          {editingLearnedId === entry.id ? <div className="space-y-2">
                            <input value={entry.topic || ''} onChange={event => setLearnedEntries(current => current.map(item => item.id === entry.id ? { ...item, topic: event.target.value } : item))} placeholder="Topic" className="w-full rounded border border-slate-300 p-2 text-xs" />
                            <textarea value={entry.text} onChange={event => setLearnedEntries(current => current.map(item => item.id === entry.id ? { ...item, text: event.target.value } : item))} rows={4} className="w-full rounded border border-slate-300 p-2 text-xs" />
                            <div className="flex items-center justify-between gap-2">
                              <select value={entry.scope === 'primary' ? 'shared' : entry.scope} onChange={event => setLearnedEntries(current => current.map(item => item.id === entry.id ? { ...item, scope: event.target.value as LearnedInformationEntry['scope'] } : item))} className="rounded border border-slate-300 p-2 text-xs">
                                <option value="shared">Customer replies</option><option value="internal">Internal, not used in replies</option>
                              </select>
                              <div className="flex gap-2"><button onClick={() => setEditingLearnedId(null)} className="rounded border border-slate-300 px-3 py-1.5 text-xs">Cancel</button><button onClick={() => handleSaveLearnedEntry(entry)} className="rounded bg-indigo-600 px-3 py-1.5 text-xs font-bold text-white">Save</button></div>
                            </div>
                          </div> : <div className="flex items-start justify-between gap-3">
                            <label className="mt-0.5 flex shrink-0 items-center" title={`Select ${entry.topic || entry.type}`}>
                              <input type="checkbox" checked={selectedLearnedIds.has(entry.id)} onChange={() => toggleLearnedSelection(entry.id)} className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500" />
                            </label>
                            <div className="min-w-0 flex-1 text-left">
                              <p className="text-xs font-bold text-slate-800">{entry.topic || entry.type}</p>
                              <p className="mt-1 whitespace-pre-wrap text-[11px] text-slate-600">{entry.text}</p>
                              <p className="mt-1 flex flex-wrap gap-1.5 text-[10px] font-semibold">
                                <span className="text-indigo-700">{entry.scope === 'primary' || entry.scope === 'shared' ? 'Customer replies' : 'Internal'}</span>
                                <span className={entry.review_status === 'approved' ? 'text-emerald-700' : 'text-amber-700'}>{entry.review_status === 'approved' ? (entry.retrieval_enabled ? 'Approved and active' : 'Approved, not injected') : 'Needs review'}</span>
                                {entry.review_source && <span className="text-slate-500">{entry.review_source === 'ai-redrafted' ? 'AI redrafted' : entry.review_source === 'ai-drafted' ? 'AI drafted' : entry.review_source === 'message-correction' ? 'Message correction' : 'Staff-edited reply'}</span>}
                              </p>
                              {entry.review_note && <p className="mt-1 text-[10px] text-amber-700">{entry.review_note}</p>}
                            </div>
                            <div className="flex shrink-0 gap-1">
                              <button onClick={() => setEditingLearnedId(entry.id)} className="rounded p-1.5 text-indigo-600 hover:bg-indigo-50" title="Edit learned rule"><Edit className="h-3.5 w-3.5" /></button>
                              {section === 'pending' && <>
                                <button onClick={() => handleRedraftLearnedEntry(entry.id)} className="rounded border border-indigo-200 px-2 py-1 text-[10px] font-bold text-indigo-700 hover:bg-indigo-50" title="Ask AI to improve this draft">Redraft</button>
                                <button onClick={() => handleApproveLearnedEntry(entry.id)} className="rounded border border-emerald-200 px-2 py-1 text-[10px] font-bold text-emerald-700 hover:bg-emerald-50" title="Approve learned rule">Approve</button>
                                <button onClick={() => handleArchiveLearnedEntry(entry.id)} className="rounded border border-slate-200 px-2 py-1 text-[10px] font-bold text-slate-600 hover:bg-slate-50" title="Archive learned rule (not injected)">Archive</button>
                              </>}
                              {section === 'active' && (
                                <button onClick={() => handleArchiveLearnedEntry(entry.id)} className="rounded border border-slate-200 px-2 py-1 text-[10px] font-bold text-slate-600 hover:bg-slate-50" title="Archive learned rule (not injected)">Archive</button>
                              )}
                              {section === 'archived' && (
                                <button onClick={() => handleApproveLearnedEntry(entry.id)} className="rounded border border-emerald-200 px-2 py-1 text-[10px] font-bold text-emerald-700 hover:bg-emerald-50" title="Restore learned rule to active">Approve</button>
                              )}
                              <button onClick={() => handleDeleteLearnedEntry(entry.id)} className="rounded p-1.5 text-rose-600 hover:bg-rose-50" title="Delete learned rule"><Trash2 className="h-3.5 w-3.5" /></button>
                            </div>
                          </div>}
                        </div>
                      );

                      return (
                        <div className="divide-y divide-slate-200">
                          <div>
                            <div className="bg-amber-50/60 px-3 py-1.5 text-[11px] font-bold text-amber-900">Needs review ({pendingEntries.length})</div>
                            {pendingEntries.length === 0 ? (
                              <p className="p-3 text-xs text-slate-500">All caught up — no entries waiting for your review.</p>
                            ) : (
                              <div className="divide-y divide-slate-100">
                                {pendingEntries.map(entry => renderLearnedEntryRow(entry, 'pending'))}
                              </div>
                            )}
                          </div>

                          <details className="group">
                            <summary className="cursor-pointer bg-emerald-50/50 px-3 py-2 text-[11px] font-bold text-emerald-900 hover:bg-emerald-50">
                              Approved &amp; active ({activeEntries.length})
                            </summary>
                            {activeEntries.length === 0 ? (
                              <p className="p-3 text-xs text-slate-500">No active learned rules yet.</p>
                            ) : (
                              <div className="divide-y divide-slate-100">
                                {activeEntries.map(entry => renderLearnedEntryRow(entry, 'active'))}
                              </div>
                            )}
                          </details>

                          <details className="group">
                            <summary className="cursor-pointer bg-slate-50 px-3 py-2 text-[11px] font-bold text-slate-700 hover:bg-slate-100">
                              Archived / not injected ({archivedEntries.length})
                            </summary>
                            {archivedEntries.length === 0 ? (
                              <p className="p-3 text-xs text-slate-500">No archived learned rules.</p>
                            ) : (
                              <div className="divide-y divide-slate-100">
                                {archivedEntries.map(entry => renderLearnedEntryRow(entry, 'archived'))}
                              </div>
                            )}
                          </details>
                        </div>
                      );
                    })()}
                  </div>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div><h3 className="text-xs font-bold text-slate-800">SMS learning trial</h3><p className="mt-0.5 text-[10px] text-slate-500">Turn reusable booking, service, price and link wording into variable-based templates. Preview first, then add only the kept templates to review. It never sends SMS.</p></div>
                    <button type="button" onClick={handlePreviewSmsPairLearnings} disabled={generatingSmsLearningPreview} className="shrink-0 rounded border border-indigo-300 bg-white px-2 py-1.5 text-[10px] font-bold text-indigo-800 hover:bg-indigo-50 disabled:opacity-50">{generatingSmsLearningPreview ? 'Analysing...' : 'Preview 50 pairs'}</button>
                  </div>
                  {smsLearningPreview && <div className="mt-3 space-y-3">
                    <div className="flex items-center justify-between gap-2"><p className="text-[10px] font-semibold text-slate-600">Sampled {smsLearningPreview.sampled}. Kept as possible guidance: {smsLearningPreview.candidates.length}. Rejected: {smsLearningPreview.rejected.length}.</p>{smsLearningPreview.candidates.length > 0 && <button type="button" onClick={handleImportSmsLearningCandidates} disabled={importingSmsLearningCandidates} className="shrink-0 rounded border border-emerald-300 bg-white px-2 py-1.5 text-[10px] font-bold text-emerald-800 hover:bg-emerald-50 disabled:opacity-50">{importingSmsLearningCandidates ? 'Adding…' : 'Add kept templates to review'}</button>}</div>
                    <div className="max-h-[520px] space-y-2 overflow-y-auto">
                      {smsLearningPreview.candidates.map(item => <div key={item.id} className="rounded border border-emerald-200 bg-white p-2 text-[10px]"><p className="font-bold text-emerald-800">Keep — {item.topic}</p><p className="mt-1 text-slate-700"><strong>When:</strong> {item.applies_when}</p><p className="mt-1 text-slate-700"><strong>Guidance:</strong> {item.instruction}</p>{item.example_reply && <p className="mt-1 text-slate-700"><strong>Example:</strong> {item.example_reply}</p>}<p className="mt-1 text-slate-500"><strong>Why:</strong> {item.reason}</p><p className="mt-1 text-slate-500"><strong>Source:</strong> {item.customer} → {item.reply}</p></div>)}
                      {smsLearningPreview.rejected.map(item => <div key={item.id} className="rounded border border-rose-200 bg-white p-2 text-[10px]"><p className="font-bold text-rose-800">Rejected</p><p className="mt-1 text-slate-600"><strong>Why:</strong> {item.reason}</p><p className="mt-1 text-slate-500"><strong>Source:</strong> {item.customer} → {item.reply}</p></div>)}
                    </div>
                  </div>}
                </div>
                
                {/* List of files */}
                <div>
                  <h3 className="text-xs font-bold text-slate-700 mb-2 font-sans">Files loaded in /backend/knowledge/</h3>
                  <div className="border border-slate-200 rounded-lg divide-y divide-slate-150 overflow-hidden bg-slate-50">
                    {loadingFiles ? (
                      <div className="p-4 text-center text-xs text-slate-400">
                        Retrieving knowledge files...
                      </div>
                    ) : knowledgeFiles.length === 0 ? (
                      <div className="p-4 text-center text-xs text-slate-400">
                        No files uploaded yet. Add FAQs or training sheets.
                      </div>
                    ) : (
                      knowledgeFiles.map((file) => (
                        <div key={file.name} className="p-3 flex justify-between items-center text-xs font-sans hover:bg-slate-100 transition-colors">
                          <span className="font-medium text-slate-700 flex items-center gap-1.5">
                            <File className="w-3.5 h-3.5 text-slate-400" />
                            {file.name}
                            <span className="text-[9px] text-slate-400 font-semibold bg-slate-200 px-1.5 py-0.5 rounded ml-1.5">
                              {formatSize(file.sizeBytes)}
                            </span>
                          </span>
                          <div className="flex items-center gap-1.5">
                            <button
                              onClick={() => handleOpenEdit(file)}
                              title="Edit or moderate document"
                              className="p-1 hover:bg-slate-200 rounded text-slate-600 hover:text-indigo-600 cursor-pointer transition-colors"
                            >
                              <Edit className="w-3.5 h-3.5" />
                            </button>
                            <button
                              onClick={() => handleDeleteFile(file.name)}
                              title="Delete document"
                              className="p-1 hover:bg-rose-100 rounded text-slate-650 hover:text-rose-650 cursor-pointer transition-colors"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>

                {/* Upload knowledge file */}
                <div className="flex flex-col gap-2">
                  <label className="text-xs font-bold text-slate-700 font-sans">Upload Knowledge File (.jsonl, .txt)</label>
                  <div className="border-2 border-dashed border-slate-300 rounded-xl p-6 bg-slate-50 hover:bg-slate-100/50 transition-colors flex flex-col items-center justify-center gap-2 cursor-pointer relative">
                    <input
                      type="file"
                      accept=".txt,.jsonl"
                      onChange={handleKnowledgeUpload}
                      disabled={uploadingKnowledge}
                      className="absolute inset-0 opacity-0 w-full h-full cursor-pointer"
                    />
                    <UploadCloud className="w-8 h-8 text-slate-400" />
                    <span className="text-xs font-semibold text-slate-650 font-sans">
                      {uploadingKnowledge ? 'Uploading file...' : 'Click or Drag File Here to Upload'}
                    </span>
                    <span className="text-[9px] text-slate-400 font-sans">Supported formats: Text (.txt) or JSON Lines (.jsonl)</span>
                  </div>
                </div>

              </div>
            </details>

            {/* Google Calendar Section */}
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2">
                <Calendar className="w-5 h-5 text-indigo-650" />
                <h2 className="font-bold text-slate-800 text-sm">Google Calendar Account Integration</h2>
              </summary>
              <div className="p-3 sm:p-5 flex flex-col gap-5">
                
                {/* Status indicator */}
                <div className="flex items-center justify-between p-3.5 rounded-lg bg-slate-50 border border-slate-200 text-xs font-sans">
                  <span className="font-semibold text-slate-700">Calendar Bind Mode:</span>
                  {hasGoogleCreds ? (
                    <span className="bg-emerald-100 text-emerald-800 px-3 py-1 rounded-full font-bold flex items-center gap-1.5 border border-emerald-200 text-[10px] font-sans">
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-650" />
                      Active Google Calendar Connection
                    </span>
                  ) : (
                    <span className="bg-slate-200 text-slate-700 px-3 py-1 rounded-full font-bold flex items-center gap-1.5 border border-slate-350 text-[10px] font-sans">
                      <AlertCircle className="w-3.5 h-3.5 text-slate-500" />
                      SQLite Database Fallback Mode
                    </span>
                  )}
                </div>

                {/* Upload credentials uploader */}
                <div className="flex flex-col gap-2">
                  <label className="text-xs font-bold text-slate-700 flex items-center gap-1 font-sans">
                    Upload GCP Service Account JSON key
                  </label>
                  <div className="border-2 border-dashed border-slate-300 rounded-xl p-6 bg-slate-50 hover:bg-slate-100/50 transition-colors flex flex-col items-center justify-center gap-2 cursor-pointer relative">
                    <input
                      type="file"
                      accept=".json"
                      onChange={handleCredentialsUpload}
                      disabled={uploadingCreds}
                      className="absolute inset-0 opacity-0 w-full h-full cursor-pointer"
                    />
                    <UploadCloud className="w-8 h-8 text-slate-400" />
                    <span className="text-xs font-semibold text-slate-650 font-sans">
                      {uploadingCreds ? 'Uploading credentials...' : 'Click to Upload JSON Key File'}
                    </span>
                    <span className="text-[9px] text-slate-400 font-sans">Overwrites backend service_account.json to bind active calendar connection.</span>
                  </div>
                </div>

              </div>
            </details>

            {/* Services Configuration Card */}
            <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden flex flex-col">
              <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2">
                <Sliders className="w-5 h-5 text-indigo-650" />
                <h2 className="font-bold text-slate-800 text-sm">Services & Booking Configuration</h2>
              </summary>
              
              <div className="p-3 sm:p-5 flex flex-col gap-6 font-sans">
                
                {/* Public Webpage Toggle */}
                <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl flex items-center justify-between gap-4">
                  <div className="flex items-start gap-3 min-w-0">
                    <Globe className="w-4 h-4 text-indigo-600 mt-0.5 shrink-0" />
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <p className="text-xs font-bold text-slate-800">Public Webpage</p>
                        <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${publicWebpageEnabled ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' : 'bg-slate-200 text-slate-600'}`}>
                          {publicWebpageEnabled ? 'Online' : 'Offline'}
                        </span>
                      </div>
                      <p className="text-[10px] text-slate-500 mt-0.5">
                        Enable or disable the public landing and booking webpage (<code className="font-mono text-[9px] bg-slate-200/60 px-1 py-0.5 rounded">/</code> and <code className="font-mono text-[9px] bg-slate-200/60 px-1 py-0.5 rounded">/booking</code>). When disabled, the public page is offline while your admin portal and SMS triage remain fully active.
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 shrink-0">
                    <a
                      href="/?edit=1"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-50 transition-colors"
                    >
                      <Edit className="w-3.5 h-3.5" />
                      Edit Website Directly
                    </a>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={publicWebpageEnabled}
                      aria-label="Public Webpage"
                      disabled={savingPublicWebpage}
                      onClick={handlePublicWebpageToggle}
                      className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer disabled:opacity-50 ${publicWebpageEnabled ? 'bg-indigo-600' : 'bg-slate-300'}`}
                    >
                      <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${publicWebpageEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                    </button>
                  </div>
                </div>

                {/* SMS Template Section */}
                <div className="flex flex-col gap-2.5 pb-5 border-b border-slate-150">
                  <div>
                    <h3 className="font-bold text-slate-800 text-xs flex items-center gap-1.5">
                      <FileText className="w-3.5 h-3.5 text-indigo-650" />
                      Booking SMS Confirmation Template
                    </h3>
                    <p className="text-[10px] text-slate-500 mt-0.5">Customize the SMS sent after scheduling. Booking tokens: <code>{`{name}`}</code>, <code>{`{service}`}</code>, and <code>{`{time}`}</code>. Saved business variable tokens also work, such as <code>{`{street_address}`}</code>.</p>
                  </div>
                  <div className="flex gap-2">
                    <textarea
                      value={smsTemplate}
                      onChange={(e) => setSmsTemplate(e.target.value)}
                      rows={2}
                      className="flex-1 font-mono text-[11px] p-2.5 rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                    <button
                      onClick={handleSaveSmsTemplate}
                      disabled={savingSmsTemplate}
                      className="bg-indigo-600 hover:bg-indigo-700 text-white font-bold text-xs px-4 py-2 rounded-lg shadow-sm transition-all cursor-pointer h-fit self-end shrink-0"
                    >
                      {savingSmsTemplate ? 'Saving...' : 'Save Template'}
                    </button>
                  </div>
                </div>

                <div className="flex flex-col gap-3 pb-5 border-b border-slate-150">
                  <div>
                    <h3 className="font-bold text-slate-800 text-xs flex items-center gap-1.5">
                      <BellRing className="w-3.5 h-3.5 text-amber-600" />
                      Automatic Booking Reminder
                    </h3>
                    <p className="text-[10px] text-slate-500 mt-0.5">Send one reminder before each booking from its selected provider SMS line. Tokens include <code>{`{name}`}</code>, <code>{`{service}`}</code>, <code>{`{time}`}</code>, <code>{`{date}`}</code>, <code>{`{provider}`}</code> and all saved business variables.</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-4">
                    <label className="flex items-center gap-2 text-xs font-bold text-slate-700">
                      <input type="checkbox" checked={bookingReminder.enabled} onChange={event => setBookingReminder(current => ({ ...current, enabled: event.target.checked }))} className="h-4 w-4 accent-indigo-600" />
                      Enabled
                    </label>
                    <label className="flex items-center gap-2 text-xs font-bold text-slate-700">
                      Send
                      <input type="number" min={5} max={10080} value={bookingReminder.minutesBefore} onChange={event => setBookingReminder(current => ({ ...current, minutesBefore: Math.max(5, Number(event.target.value) || 60) }))} className="w-20 rounded-lg border border-slate-300 px-2 py-1.5 text-xs" />
                      minutes before
                    </label>
                  </div>
                  <textarea value={bookingReminder.template} onChange={event => setBookingReminder(current => ({ ...current, template: event.target.value }))} rows={3} className="w-full font-mono text-[11px] p-2.5 rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-indigo-500" />
                  <button onClick={handleSaveBookingReminder} disabled={savingBookingReminder || !bookingReminder.template.trim()} className="self-end rounded-lg bg-amber-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-amber-400 disabled:opacity-50">
                    {savingBookingReminder ? 'Saving...' : 'Save Reminder'}
                  </button>
                </div>

                {/* Minimum Booking Advance Notice Section */}
                <div className="flex flex-col gap-3 pb-5 border-b border-slate-150">
                  <div>
                    <h3 className="font-bold text-slate-800 text-xs flex items-center gap-1.5">
                      <Clock className="w-3.5 h-3.5 text-indigo-600" />
                      Minimum Booking Advance Notice
                    </h3>
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      Clients must book at least this many minutes in advance (applies to online bookings and AI SMS replies). Set to 0 to allow immediate bookings.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <label className="flex items-center gap-2 text-xs font-bold text-slate-700">
                      Require at least
                      <input
                        type="number"
                        min={0}
                        max={10080}
                        step={1}
                        data-testid="min-booking-notice-input"
                        value={minBookingNoticeInput}
                        onChange={event => setMinBookingNoticeInput(event.target.value)}
                        className="w-24 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-semibold text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      minutes in advance
                      <span className="text-[10px] font-normal text-slate-400">
                        (current: {minBookingNoticeMinutes} min)
                      </span>
                    </label>
                    <button
                      type="button"
                      data-testid="save-min-booking-notice-button"
                      onClick={handleSaveMinBookingNotice}
                      disabled={savingMinBookingNotice}
                      className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-bold text-white hover:bg-indigo-700 disabled:opacity-50 cursor-pointer"
                    >
                      {savingMinBookingNotice ? 'Saving...' : 'Save Notice'}
                    </button>
                  </div>
                </div>

                {/* Services List Section */}
                <div className="flex flex-col gap-4">
                  <div>
                    <h3 className="font-bold text-slate-800 text-xs">Manage Service Items</h3>
                    <p className="text-[10px] text-slate-500 mt-0.5">Every service is available to the SMS assistant.</p>
                  </div>

                  {/* List of services */}
                  <div className="border border-slate-200 rounded-lg overflow-hidden bg-slate-50 divide-y divide-slate-200 max-h-[250px] overflow-y-auto">
                    {services.length === 0 ? (
                      <div className="py-8 text-center text-xs text-slate-400">
                        No services configured. Use the form below to add.
                      </div>
                    ) : (
                      services.map((srv, index) => {
                        if (editingServiceId === srv.id) {
                          return (
                            <form key={srv.id} onSubmit={handleUpdateService} className="p-3 bg-indigo-50/50 flex flex-col gap-2.5 font-sans">
                              <div className="grid grid-cols-1 md:grid-cols-5 gap-2 items-end">
                                <input
                                  type="text"
                                  value={editServiceName}
                                  onChange={(e) => setEditServiceName(e.target.value)}
                                  placeholder="Service Name"
                                  className="text-xs border border-slate-350 rounded p-1.5 focus:outline-none focus:ring-1 focus:ring-indigo-500 bg-white md:col-span-2"
                                  required
                                />
                                <input
                                  type="number"
                                  value={editServicePrice}
                                  onChange={(e) => setEditServicePrice(parseInt(e.target.value) || 0)}
                                  placeholder="Price ($)"
                                  className="text-xs border border-slate-355 rounded p-1.5 focus:outline-none focus:ring-1 focus:ring-indigo-500 bg-white"
                                  min="1"
                                  required
                                />
                                <input
                                  type="number"
                                  value={editServiceDuration}
                                  onChange={(e) => setEditServiceDuration(parseInt(e.target.value) || 0)}
                                  placeholder="Duration (mins)"
                                  className="text-xs border border-slate-355 rounded p-1.5 focus:outline-none focus:ring-1 focus:ring-indigo-500 bg-white"
                                  min="5"
                                  required
                                />
                                <label className="flex flex-col gap-1 text-[10px] font-semibold text-slate-600">
                                  Buffer After (mins)
                                  <input
                                    type="number"
                                    min={0}
                                    max={240}
                                    step={5}
                                    value={editServiceBufferMinutes}
                                    onChange={(e) => setEditServiceBufferMinutes(Math.max(0, Math.min(240, parseInt(e.target.value) || 0)))}
                                    className="text-xs font-normal border border-slate-300 rounded p-1.5 focus:outline-none focus:ring-1 focus:ring-indigo-500 bg-white"
                                  />
                                </label>
                              </div>
                              <textarea
                                value={editServiceDesc}
                                onChange={(e) => setEditServiceDesc(e.target.value)}
                                placeholder="Service description..."
                                rows={2}
                                className="text-xs border border-slate-350 rounded p-1.5 focus:outline-none focus:ring-1 focus:ring-indigo-500 bg-white"
                              />
                              {serviceAddons.length > 0 && <fieldset className="rounded border border-indigo-100 bg-white p-2"><legend className="px-1 text-[10px] font-bold text-indigo-800">Available add-ons</legend><div className="mt-1 flex flex-wrap gap-x-3 gap-y-1.5">{serviceAddons.map(addon => <label key={addon.id} className="flex items-center gap-1.5 text-[10px] text-slate-700"><input type="checkbox" checked={editServiceAddonIds.includes(addon.id)} onChange={() => setEditServiceAddonIds(current => current.includes(addon.id) ? current.filter(id => id !== addon.id) : [...current, addon.id])} className="h-3.5 w-3.5 accent-indigo-600" />{addon.name}</label>)}</div></fieldset>}
                              <div className="flex items-center justify-between">
                                <label className="flex items-center gap-2 cursor-pointer select-none">
                                  <button
                                    type="button"
                                    onClick={() => setEditServiceShowDuration(p => !p)}
                                    className={`relative w-8 h-4 rounded-full transition-colors cursor-pointer ${editServiceShowDuration ? 'bg-indigo-600' : 'bg-slate-300'}`}
                                  >
                                    <span className={`absolute top-0.5 left-0.5 w-3 h-3 rounded-full bg-white shadow-sm transition-transform ${editServiceShowDuration ? 'translate-x-4' : 'translate-x-0'}`} />
                                  </button>
                                  <span className="text-[10px] text-slate-650 font-bold select-none">
                                    {editServiceShowDuration ? 'Show duration on booking form' : 'Hide duration on booking form'}
                                  </span>
                                </label>
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={cancelEditService}
                                    className="px-2.5 py-1 text-[10px] font-bold border border-slate-300 rounded text-slate-600 hover:bg-slate-100 transition-all cursor-pointer bg-white"
                                  >
                                    Cancel
                                  </button>
                                  <button
                                    type="submit"
                                    className="px-2.5 py-1 text-[10px] font-bold bg-indigo-650 hover:bg-indigo-700 text-white rounded shadow-sm transition-all cursor-pointer"
                                  >
                                    Update
                                  </button>
                                </div>
                              </div>
                            </form>
                          );
                        }
                        return (
                          <div
                            key={srv.id}
                            draggable={editingServiceId !== srv.id}
                            onDragStart={(e) => handleDragStart(e, index)}
                            onDragOver={(e) => handleDragOver(e, index)}
                            onDragEnd={handleDragEnd}
                            className={`p-3 flex justify-between items-start gap-4 hover:bg-slate-100/50 transition-colors select-none cursor-grab active:cursor-grabbing ${
                              draggedIndex === index ? 'opacity-40 bg-indigo-50/30 border-y border-dashed border-indigo-200' : ''
                            }`}
                          >
                            <div className="flex items-start gap-2.5">
                              <GripVertical className="w-4 h-4 text-slate-400 mt-0.5 shrink-0" />
                              <div className="flex flex-col gap-1">
                                <span className="font-bold text-slate-800 text-xs flex items-center gap-1.5">
                                  {srv.name}
                                  {srv.showDuration !== false && (
                                    <span className="text-[9px] bg-slate-200 text-slate-650 font-bold px-1.5 py-0.5 rounded">
                                      {srv.duration} mins
                                    </span>
                                  )}
                                  {(srv.bufferMinutes ?? 0) > 0 && (
                                    <span className="text-[9px] bg-indigo-50 text-indigo-700 font-semibold px-1.5 py-0.5 rounded border border-indigo-200">
                                      +{srv.bufferMinutes}m buffer
                                    </span>
                                  )}
                                  {srv.showDuration === false && (
                                    <span className="text-[9px] bg-amber-100 text-amber-700 font-bold px-1.5 py-0.5 rounded border border-amber-200">
                                      duration hidden
                                    </span>
                                  )}
                                  {srv.isActive === false && (
                                    <span className="text-[9px] bg-slate-200 text-slate-600 font-bold px-1.5 py-0.5 rounded border border-slate-300">
                                      hidden from bookings
                                    </span>
                                  )}
                                </span>
                                <span className="text-[10px] text-slate-500 line-clamp-2">{srv.description}</span>
                                {(srv.addonIds || []).length > 0 && <span className="text-[10px] font-semibold text-indigo-700">{(srv.addonIds || []).length} available add-on{(srv.addonIds || []).length === 1 ? '' : 's'}</span>}
                              </div>
                            </div>
                            <div className="flex items-center gap-3 shrink-0">
                              <span className="font-bold text-slate-800 text-xs flex items-center">
                                <DollarSign className="w-3.5 h-3.5 text-slate-400 stroke-[2.5]" />
                                {srv.price}
                              </span>
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => toggleServiceBookingVisibility(srv.id)}
                                  className={`p-1 rounded transition-colors cursor-pointer ${srv.isActive === false ? 'text-slate-500 hover:bg-slate-200' : 'text-emerald-600 hover:bg-emerald-100'}`}
                                  title={srv.isActive === false ? 'Show on booking page' : 'Hide from booking page'}
                                  aria-label={srv.isActive === false ? `Show ${srv.name} on booking page` : `Hide ${srv.name} from booking page`}
                                >
                                  {srv.isActive === false ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                                </button>
                                <button
                                  onClick={() => startEditService(srv)}
                                  className="p-1 hover:bg-indigo-100 rounded text-indigo-600 transition-colors cursor-pointer"
                                  title="Edit service"
                                >
                                  <Edit className="w-3.5 h-3.5" />
                                </button>
                                <button
                                  onClick={() => handleDeleteService(srv.id)}
                                  className="p-1 hover:bg-rose-100 rounded text-rose-600 transition-colors cursor-pointer"
                                  title="Delete service"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>

                  {/* Add Service form */}
                  <form onSubmit={handleAddService} className="p-3.5 bg-slate-50 border border-slate-200 rounded-lg flex flex-col gap-3">
                    <h4 className="font-bold text-slate-700 text-xs flex items-center gap-1">
                      <Plus className="w-3.5 h-3.5 text-slate-400" />
                      Add New Service
                    </h4>
                    <div className="grid grid-cols-1 md:grid-cols-5 gap-2 items-end">
                      <input
                        type="text"
                        value={newServiceName}
                        onChange={(e) => setNewServiceName(e.target.value)}
                        placeholder="Service Name (e.g. Full Massage)"
                        className="text-xs border border-slate-300 rounded p-2 focus:outline-none focus:ring-1 focus:ring-indigo-500 md:col-span-2"
                        required
                      />
                      <input
                        type="number"
                        value={newServicePrice}
                        onChange={(e) => setNewServicePrice(parseInt(e.target.value) || 0)}
                        placeholder="Price ($)"
                        className="text-xs border border-slate-300 rounded p-2 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                        min="1"
                        required
                      />
                      <input
                        type="number"
                        value={newServiceDuration}
                        onChange={(e) => setNewServiceDuration(parseInt(e.target.value) || 0)}
                        placeholder="Duration (mins)"
                        className="text-xs border border-slate-300 rounded p-2 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                        min="5"
                        required
                      />
                      <label className="flex flex-col gap-1 text-[10px] font-semibold text-slate-600">
                        Buffer After (mins)
                        <input
                          type="number"
                          min={0}
                          max={240}
                          step={5}
                          value={newServiceBufferMinutes}
                          onChange={(e) => setNewServiceBufferMinutes(Math.max(0, Math.min(240, parseInt(e.target.value) || 0)))}
                          className="text-xs font-normal border border-slate-300 rounded p-2 focus:outline-none focus:ring-1 focus:ring-indigo-500 bg-white"
                        />
                      </label>
                    </div>
                    <textarea
                      value={newServiceDesc}
                      onChange={(e) => setNewServiceDesc(e.target.value)}
                      placeholder="Service description detailing what's included..."
                      rows={2}
                      className="text-xs border border-slate-300 rounded p-2 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                    />
                    {serviceAddons.length > 0 && <fieldset className="rounded border border-slate-200 bg-white p-2.5"><legend className="px-1 text-[10px] font-bold text-slate-700">Available add-ons</legend><p className="mb-2 text-[10px] text-slate-500">Select any add-ons that can be used with this service.</p><div className="flex flex-wrap gap-x-3 gap-y-2">{serviceAddons.map(addon => <label key={addon.id} className="flex items-center gap-1.5 text-[11px] text-slate-700"><input type="checkbox" checked={newServiceAddonIds.includes(addon.id)} onChange={() => setNewServiceAddonIds(current => current.includes(addon.id) ? current.filter(id => id !== addon.id) : [...current, addon.id])} className="h-4 w-4 accent-indigo-600" />{addon.name}</label>)}</div></fieldset>}
                    <div className="flex items-center justify-between">
                      {/* Show/hide duration toggle */}
                      <label className="flex items-center gap-2 cursor-pointer select-none">
                        <button
                          type="button"
                          onClick={() => setNewServiceShowDuration(p => !p)}
                          className={`relative w-9 h-5 rounded-full transition-colors cursor-pointer ${newServiceShowDuration ? 'bg-indigo-600' : 'bg-slate-300'}`}
                        >
                          <span className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white shadow-sm transition-transform ${newServiceShowDuration ? 'translate-x-4' : 'translate-x-0'}`} />
                        </button>
                        <span className="text-[10px] text-slate-600 font-semibold">
                          {newServiceShowDuration ? 'Show duration on booking form' : 'Hide duration on booking form'}
                        </span>
                      </label>
                      <button
                        type="submit"
                        className="bg-slate-800 hover:bg-slate-700 text-white font-bold text-[11px] px-3.5 py-1.5 rounded shadow-sm transition-all cursor-pointer border border-transparent"
                      >
                        Add to list
                      </button>
                    </div>
                  </form>

                  <section className="rounded-lg border border-emerald-200 bg-emerald-50/40 p-3.5" aria-labelledby="add-addon-heading">
                    <div className="mb-3">
                      <h4 id="add-addon-heading" className="flex items-center gap-1 text-xs font-bold text-emerald-950"><Plus className="h-3.5 w-3.5" />Add New Add-on</h4>
                      <p className="mt-1 text-[10px] text-emerald-900">Add an optional extra and choose the shared services it can be used with. Extra time is optional and normally stays at 0.</p>
                    </div>
                    <form onSubmit={handleAddAddon} className="flex flex-col gap-2.5">
                      <input type="text" value={newAddonName} onChange={event => setNewAddonName(event.target.value)} placeholder="Add-on name" required className="w-full rounded border border-emerald-200 bg-white p-2 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-600" />
                      <div className="grid grid-cols-2 gap-2">
                        <label className="text-[10px] font-bold text-slate-700">Cost ($)<input type="number" min="0" value={newAddonPrice} onChange={event => setNewAddonPrice(Math.max(0, parseInt(event.target.value) || 0))} className="mt-1 w-full rounded border border-emerald-200 bg-white p-2 text-xs font-normal" /></label>
                        <label className="text-[10px] font-bold text-slate-700">Extra time (mins)<input type="number" min="0" value={newAddonExtraTime} onChange={event => setNewAddonExtraTime(Math.max(0, parseInt(event.target.value) || 0))} className="mt-1 w-full rounded border border-emerald-200 bg-white p-2 text-xs font-normal" /></label>
                      </div>
                      <textarea value={newAddonDescription} onChange={event => setNewAddonDescription(event.target.value)} placeholder="Optional add-on description" rows={2} className="w-full rounded border border-emerald-200 bg-white p-2 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-600" />
                      <fieldset className="rounded border border-emerald-200 bg-white p-2.5"><legend className="px-1 text-[10px] font-bold text-emerald-900">Available with shared services</legend>{services.length ? <div className="mt-1 flex flex-col gap-2">{services.map(service => <label key={service.id} className="flex min-h-7 items-center gap-2 text-[11px] text-slate-700"><input type="checkbox" checked={newAddonServiceIds.includes(service.id)} onChange={() => setNewAddonServiceIds(current => current.includes(service.id) ? current.filter(id => id !== service.id) : [...current, service.id])} className="h-4 w-4 accent-emerald-600" />{service.name}</label>)}</div> : <p className="mt-1 text-[10px] text-slate-500">Create a service first, then choose it here.</p>}</fieldset>
                      <button type="submit" className="self-end rounded bg-emerald-700 px-3.5 py-2 text-[11px] font-bold text-white hover:bg-emerald-800">Add add-on</button>
                    </form>
                    {serviceAddons.length > 0 && <div className="mt-4 border-t border-emerald-200 pt-3"><p className="text-[10px] font-bold uppercase tracking-wide text-emerald-900">Current add-ons</p><div className="mt-2 space-y-2">{serviceAddons.map(addon => <div key={addon.id} className="rounded border border-emerald-100 bg-white p-2.5"><div className="flex items-start justify-between gap-2"><div><p className="text-xs font-bold text-slate-800">{addon.name} <span className="text-emerald-700">${addon.price}</span>{addon.extraTime > 0 && <span className="ml-1 text-[10px] font-semibold text-slate-500">+{addon.extraTime} min</span>}</p>{addon.description && <p className="mt-0.5 text-[10px] text-slate-500">{addon.description}</p>}</div><button type="button" onClick={() => handleDeleteAddon(addon.id)} className="rounded p-1 text-rose-600 hover:bg-rose-50" title="Delete add-on"><Trash2 className="h-3.5 w-3.5" /></button></div><fieldset className="mt-2"><legend className="text-[10px] font-semibold text-slate-600">Available with</legend><div className="mt-1 flex flex-wrap gap-x-3 gap-y-1.5">{services.map(service => <label key={service.id} className="flex items-center gap-1.5 text-[10px] text-slate-700"><input type="checkbox" checked={(addon.serviceIds ?? []).includes(service.id)} onChange={() => toggleAddonService(addon.id, service.id)} className="h-3.5 w-3.5 accent-emerald-600" />{service.name}</label>)}</div>{services.length === 0 && <p className="mt-1 text-[10px] text-slate-500">No services available yet.</p>}</fieldset></div>)}</div></div>}
                  </section>

                  {/* Save services control */}
                  <div className="flex justify-end pt-2 border-t border-slate-150">
                    <button
                      onClick={handleSaveServices}
                      disabled={savingServices}
                      className="bg-indigo-600 hover:bg-indigo-700 text-white font-bold text-xs px-4 py-2.5 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent"
                    >
                      {savingServices ? 'Saving catalogue...' : 'Save Services & Add-ons'}
                    </button>
                  </div>

                  {/* Standalone Booking Form Embedding Snippet */}
                  <div className="mt-4 flex flex-col gap-4 font-sans">

                    {/* Option 1: Native inline booking interface (Recommended) */}
                    <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl flex flex-col gap-2">
                      <div className="flex justify-between items-center">
                        <span className="font-bold text-slate-700 text-xs flex items-center gap-1.5">
                          <Calendar className="w-3.5 h-3.5 text-indigo-500" /> Option A: Native Inline Embed (Recommended)
                        </span>
                        <button
                          onClick={copyScriptCode}
                          className="flex items-center gap-1 text-[10px] font-bold text-indigo-700 hover:text-indigo-900 bg-white px-2.5 py-1 rounded border border-indigo-200 shadow-2xs transition-colors cursor-pointer"
                        >
                          {copiedEmbed ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                          {copiedEmbed ? 'Copied!' : 'Copy Script'}
                        </button>
                      </div>
                      <pre className="text-[10px] font-mono text-slate-700 bg-white p-2.5 rounded border border-slate-200 overflow-x-auto whitespace-pre leading-relaxed select-all">
                        {embedScriptCode}
                      </pre>
                      <p className="text-[9px] text-slate-500 leading-relaxed">
                        Renders native booking cards directly on your website without an iframe. Services, prices, durations and availability are loaded live from this booking application whenever the page opens.
                      </p>
                    </div>

                    {/* Option 2: Standard Iframe Fallback */}
                    <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl flex flex-col gap-2">
                      <div className="flex justify-between items-center">
                        <span className="font-bold text-slate-700 text-xs flex items-center gap-1.5">
                          <Calendar className="w-3.5 h-3.5 text-slate-400" /> Option B: Simple Iframe Embed
                        </span>
                        <button
                          onClick={copyIframeCode}
                          className="flex items-center gap-1 text-[10px] font-bold text-indigo-700 hover:text-indigo-900 bg-white px-2.5 py-1 rounded border border-indigo-200 shadow-2xs transition-colors cursor-pointer"
                        >
                          {copiedIframe ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                          {copiedIframe ? 'Copied!' : 'Copy Iframe'}
                        </button>
                      </div>
                      <code className="text-[10px] font-mono text-slate-700 bg-white p-2.5 rounded border border-slate-200 select-all break-all leading-normal">
                        {embedIframeCode}
                      </code>
                      <p className="text-[9px] text-slate-500">
                        Traditional static height iframe. Use this if your website builder blocks custom Javascript/scripts.
                      </p>
                    </div>

                  </div>

                </div>

              </div>
            </details>

        </div>

        {/* Working Hours Card */}
        <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
          <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Calendar className="w-5 h-5 text-indigo-600" />
              <h2 className="font-bold text-slate-800 text-sm">Available Hours</h2>
            </div>
            <button
              onClick={handleSaveWorkingHours}
              disabled={savingWorkingHours || workingHours.length === 0}
              className="bg-indigo-600 hover:bg-indigo-700 disabled:opacity-40 text-white font-bold text-[11px] px-3.5 py-1.5 rounded-lg shadow-sm transition-all cursor-pointer"
            >
              {savingWorkingHours ? 'Saving...' : 'Save Hours'}
            </button>
          </summary>

          <div className="divide-y divide-slate-100">
            {workingHours.length === 0 ? (
              <div className="py-10 text-center text-xs text-slate-400">Loading working hours...</div>
            ) : (
              workingHours.map((entry, i) => (
                <div
                  key={entry.day}
                  className={`flex items-center gap-3 px-4 py-3.5 transition-colors ${entry.enabled ? 'bg-white' : 'bg-slate-50/60'}`}
                >
                  <button
                    onClick={() => updateWorkingHourField(i, 'enabled', !entry.enabled)}
                    className={`relative shrink-0 w-10 h-5 rounded-full transition-colors cursor-pointer ${entry.enabled ? 'bg-indigo-600' : 'bg-slate-300'}`}
                    aria-label={`Toggle ${entry.day}`}
                  >
                    <span className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white shadow-sm transition-transform ${entry.enabled ? 'translate-x-5' : 'translate-x-0'}`} />
                  </button>
                  <span className={`w-24 text-xs font-bold shrink-0 font-sans ${entry.enabled ? 'text-slate-800' : 'text-slate-400'}`}>
                    {entry.day}
                  </span>
                  {entry.enabled ? (
                    <div className="flex items-center gap-2 flex-1 flex-wrap">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[10px] text-slate-500 shrink-0">From</span>
                        <input
                          type="time"
                          value={entry.open}
                          onChange={(e) => updateWorkingHourField(i, 'open', e.target.value)}
                          className="text-xs border border-slate-300 rounded-lg px-2 py-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-slate-50 font-mono"
                        />
                      </div>
                      <div className="flex items-center gap-1.5">
                        <span className="text-[10px] text-slate-500 shrink-0">To</span>
                        <input
                          type="time"
                          value={entry.close}
                          onChange={(e) => updateWorkingHourField(i, 'close', e.target.value)}
                          className="text-xs border border-slate-300 rounded-lg px-2 py-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-slate-50 font-mono"
                        />
                      </div>
                      {/* 24hr shortcut */}
                      <button
                        onClick={() => {
                          updateWorkingHourField(i, 'open', '00:00');
                          updateWorkingHourField(i, 'close', '23:59');
                        }}
                        className="ml-auto shrink-0 text-[10px] font-bold px-2.5 py-1.5 rounded-lg bg-slate-100 hover:bg-indigo-100 hover:text-indigo-700 text-slate-500 border border-slate-200 transition-colors cursor-pointer"
                      >
                        24 hrs
                      </button>
                    </div>
                  ) : (
                    <span className="text-[10px] text-slate-400 italic">Day off</span>
                  )}
                </div>
              ))
            )}
          </div>
        </details>

        {/* Unified Single-Line SMS Transport & Android Gateway Card */}
        <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
          <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <MessageSquare className="w-5 h-5 text-indigo-600" />
              <div>
                <h2 className="font-bold text-slate-800 text-sm">SMS Transport &amp; Android Gateway</h2>
                <p className="text-[10px] text-slate-500 font-sans">Dual-active inbound webhooks feeding the single primary line, with unified outbound routing.</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void handleSaveMobileMessage(false)}
              disabled={savingMmConfig}
              className="bg-indigo-600 hover:bg-indigo-700 disabled:opacity-40 text-white font-bold text-[11px] px-3.5 py-1.5 rounded-lg shadow-sm transition-all cursor-pointer shrink-0"
            >
              {savingMmConfig ? 'Saving...' : 'Save SMS Transport'}
            </button>
          </summary>

          <div className="p-4 flex flex-col gap-5 font-sans text-xs">
            {/* Global Outbound Provider & Dual-Active Inbound Toggles */}
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-3 p-3.5 bg-slate-50 rounded-xl border border-slate-200">
              <div className="flex flex-col gap-1.5">
                <label htmlFor="outbound-sms-provider" className="text-[10px] font-bold text-slate-700 uppercase tracking-wider">
                  Outbound SMS Provider
                </label>
                <select
                  id="outbound-sms-provider"
                  value={outboundProvider}
                  onChange={(e) => setOutboundProvider(e.target.value as 'android_gateway' | 'mobilemessage')}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white font-bold text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                >
                  <option value="android_gateway">Android SMS Gateway (Default — 100% Outbound)</option>
                  <option value="mobilemessage">MobileMessage Australia</option>
                </select>
                <p className="text-[10px] text-slate-500">
                  Routes 100% of outbound AI, manual, bulk, arrival, and call wake-up SMS through the selected gateway (fail-closed on errors).
                </p>
              </div>

              <div className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3">
                <div>
                  <p className="font-bold text-slate-800 text-xs">Enable Android SMS Gateway Inbound</p>
                  <p className="text-[10px] text-slate-500 mt-0.5">Accept inbound SMS at <code>/webhook/inbound</code> into the primary line.</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={androidGatewayEnabled}
                  aria-label="Enable Android SMS Gateway Inbound"
                  onClick={() => setAndroidGatewayEnabled(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${androidGatewayEnabled ? 'bg-emerald-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${androidGatewayEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>

              <div className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3">
                <div>
                  <p className="font-bold text-slate-800 text-xs">Enable MobileMessage Inbound</p>
                  <p className="text-[10px] text-slate-500 mt-0.5">Accept inbound SMS at <code>/webhooks/sms</code> simultaneously on the primary line.</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={mobilemessageEnabled}
                  aria-label="Enable MobileMessage Inbound"
                  onClick={() => setMobilemessageEnabled(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${mobilemessageEnabled ? 'bg-emerald-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${mobilemessageEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>
            </div>

            {/* Android SMS Gateway Configuration */}
            <div className="rounded-xl border border-indigo-100 bg-indigo-50/30 p-4 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="font-bold text-slate-800 text-xs">Android SMS Gateway (`android-sms-gateway` / `sms-gateway-hub`)</h3>
                  <p className="text-[10px] text-slate-500">Dispatches via <code>/api/3rdparty/v1/message</code> with canonical UUIDv5 idempotency keys.</p>
                </div>
                <span className={`text-[10px] font-extrabold px-2.5 py-1 rounded-full ${
                  androidGatewayUrl.trim() && androidGatewayUsername.trim() && (androidGatewayPassword.trim() || hasAndroidGatewayPassword)
                    ? 'bg-emerald-100 text-emerald-700'
                    : 'bg-amber-100 text-amber-700'
                }`}>
                  {androidGatewayUrl.trim() && androidGatewayUsername.trim() && (androidGatewayPassword.trim() || hasAndroidGatewayPassword)
                    ? 'Configured'
                    : 'Needs credentials'}
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                <div className="flex flex-col gap-1 sm:col-span-2">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Gateway Base URL</label>
                  <input
                    type="url"
                    value={androidGatewayUrl}
                    onChange={(e) => setAndroidGatewayUrl(e.target.value)}
                    placeholder="https://sms-gateway-hub.fly.dev"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">SIM Slot (Optional 1–3)</label>
                  <select
                    value={androidGatewaySimNumber}
                    onChange={(e) => setAndroidGatewaySimNumber(e.target.value)}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  >
                    <option value="">Default Device SIM</option>
                    <option value="1">SIM 1</option>
                    <option value="2">SIM 2</option>
                    <option value="3">SIM 3</option>
                  </select>
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Gateway Username</label>
                  <input
                    type="text"
                    value={androidGatewayUsername}
                    onChange={(e) => setAndroidGatewayUsername(e.target.value)}
                    placeholder="e.g. sms_user"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Gateway Password</label>
                  <input
                    type="password"
                    value={androidGatewayPassword}
                    onChange={(e) => setAndroidGatewayPassword(e.target.value)}
                    placeholder={hasAndroidGatewayPassword ? 'Saved securely — enter only to replace' : '••••••••••••'}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Inbound Webhook Secret</label>
                    {hasAndroidGatewayWebhookSecret && (
                      <button
                        type="button"
                        onClick={() => void handleSaveMobileMessage(true)}
                        className="text-[9px] font-bold text-rose-600 hover:underline cursor-pointer"
                      >
                        Clear secret
                      </button>
                    )}
                  </div>
                  <input
                    type="password"
                    value={androidGatewayWebhookSecret}
                    onChange={(e) => setAndroidGatewayWebhookSecret(e.target.value)}
                    placeholder={hasAndroidGatewayWebhookSecret ? 'Saved securely — enter only to replace' : 'Optional X-Webhook-Secret / ?secret='}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
              </div>

              <div className="p-3 bg-white border border-indigo-100 rounded-lg flex flex-col gap-1.5">
                <div className="flex justify-between items-center">
                  <span className="font-bold text-indigo-900 text-[11px]">Inbound Webhook URL for Android SMS Gateway</span>
                  <button
                    type="button"
                    onClick={copyAndroidWebhookUrl}
                    className="flex items-center gap-1 text-[10px] font-bold text-indigo-700 hover:text-indigo-900 bg-indigo-50 px-2 py-1 rounded border border-indigo-200 transition-colors cursor-pointer"
                  >
                    {copiedAndroidWebhook ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                    {copiedAndroidWebhook ? 'Copied!' : 'Copy URL'}
                  </button>
                </div>
                <code className="text-[11px] font-mono text-indigo-800 bg-slate-50 p-2 rounded border border-slate-200 select-all break-all">
                  {androidWebhookUrl}
                </code>
              </div>
            </div>

            {/* MobileMessage Australia Configuration */}
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <div>
                  <span className="font-bold text-slate-800">MobileMessage Gateway (Australia)</span>
                  <p className="text-[10px] text-slate-500 mt-0.5">Can stay enabled simultaneously for inbound SMS even while Android Gateway handles 100% of outbound replies.</p>
                </div>
                <span className={`text-[10px] font-extrabold px-2.5 py-1 rounded-full ${
                  mmUsername.trim() && (mmPassword.trim() || mmHasPassword)
                    ? 'bg-emerald-100 text-emerald-700'
                    : 'bg-amber-100 text-amber-700'
                }`}>
                  {mmUsername.trim() && (mmPassword.trim() || mmHasPassword) ? 'Connected' : 'Not configured'}
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">API Username</label>
                  <input
                    type="text"
                    value={mmUsername}
                    onChange={(e) => setMmUsername(e.target.value)}
                    placeholder="e.g. user123"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">API Password</label>
                  <input
                    type="password"
                    value={mmPassword}
                    onChange={(e) => setMmPassword(e.target.value)}
                    placeholder={mmHasPassword ? 'Saved securely — enter only to replace' : '••••••••••••'}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Sender ID</label>
                  <input
                    type="text"
                    value={mmSender}
                    onChange={(e) => setMmSender(e.target.value)}
                    placeholder="e.g. 0412345678"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  />
                </div>
              </div>

              <div className="p-3 bg-white border border-slate-200 rounded-xl flex flex-col gap-1.5">
                <div className="flex justify-between items-center">
                  <span className="font-bold text-slate-800 text-[11px]">Inbound SMS Webhook URL for MobileMessage</span>
                  <button
                    type="button"
                    onClick={copyWebhookUrl}
                    className="flex items-center gap-1 text-[10px] font-bold text-indigo-700 hover:text-indigo-900 bg-slate-50 px-2 py-1 rounded border border-indigo-200 transition-colors cursor-pointer"
                  >
                    {copiedWebhook ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                    {copiedWebhook ? 'Copied!' : 'Copy Webhook URL'}
                  </button>
                </div>
                <code className="text-[11px] font-mono text-indigo-800 bg-slate-50 p-2 rounded border border-slate-200 select-all break-all">
                  {webhookUrl}
                </code>
              </div>
            </div>
          </div>
        </details>

        {/* User App, Arrival Window & Voice Calling Card */}
        <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
          <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Smartphone className="w-5 h-5 text-teal-600" />
              <div>
                <h2 className="font-bold text-slate-800 text-sm">User App, Arrival Window &amp; Voice Calling</h2>
                <p className="text-[10px] text-slate-500 font-sans">Phone-scrubbed User login, ±30m arrival check-in window, native SMS/SSE alarm triggers, and WebRTC TURN calling.</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void handleSaveUserApp(false)}
              disabled={savingUserApp}
              className="bg-teal-600 hover:bg-teal-700 disabled:opacity-40 text-white font-bold text-[11px] px-3.5 py-1.5 rounded-lg shadow-sm transition-all cursor-pointer shrink-0"
            >
              {savingUserApp ? 'Saving...' : 'Save User & Calling'}
            </button>
          </summary>

          <div className="p-4 flex flex-col gap-5 font-sans text-xs">
            {/* Live User Connection & Login Status */}
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 flex flex-col gap-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2.5">
                  <span
                    className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                      userOnline
                        ? 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                        : 'bg-slate-200/80 text-slate-700 border border-slate-300'
                    }`}
                  >
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${
                        userOnline ? 'bg-emerald-500 animate-pulse' : 'bg-slate-400'
                      }`}
                    />
                    {userOnline
                      ? `Online (${activeUserConnections} active connection${activeUserConnections === 1 ? '' : 's'})`
                      : 'Offline'}
                  </span>
                  <span className="text-[11px] text-slate-600">
                    <span className="font-semibold text-slate-700">Last login:</span>{' '}
                    {lastUserLoginAt
                      ? `${formatLoginTimestamp(lastUserLoginAt)}${lastUserLoginDevice ? ` · ${lastUserLoginDevice}` : ''}`
                      : 'Never'}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => void refreshUserAppStatus()}
                  disabled={refreshingUserStatus}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-50 text-slate-700 font-semibold text-[11px] transition-colors cursor-pointer shrink-0"
                >
                  <RefreshCw className={`w-3 h-3 ${refreshingUserStatus ? 'animate-spin' : ''}`} />
                  Refresh
                </button>
              </div>
              {userLoginHistory.length > 0 && (
                <details className="text-[11px] text-slate-600">
                  <summary className="cursor-pointer select-none font-semibold text-slate-700 hover:text-slate-900">
                    Recent session activity ({Math.min(userLoginHistory.length, 50)})
                  </summary>
                  <ul className="mt-1.5 pl-3 border-l-2 border-slate-200 flex flex-col gap-1 max-h-60 overflow-y-auto">
                    {userLoginHistory.slice(0, 50).map((entry, idx) => {
                      const eventType = entry.event || 'login';
                      const eventBadge =
                        eventType === 'crash'
                          ? { label: 'App Crash', cls: 'bg-red-100 text-red-800 border-red-300' }
                          : eventType === 'app_exit'
                            ? { label: 'App Exit', cls: 'bg-orange-100 text-orange-800 border-orange-300' }
                            : eventType === 'js_error'
                              ? { label: 'JS Error', cls: 'bg-rose-100 text-rose-800 border-rose-300' }
                              : eventType === 'logout'
                                ? { label: 'Logged Out', cls: 'bg-rose-100 text-rose-700 border-rose-200' }
                                : eventType === 'online'
                                  ? { label: 'Online', cls: 'bg-teal-100 text-teal-700 border-teal-200' }
                                  : eventType === 'offline'
                                    ? { label: 'Offline', cls: 'bg-amber-100 text-amber-800 border-amber-200' }
                                    : { label: 'Logged In', cls: 'bg-emerald-100 text-emerald-700 border-emerald-200' };
                      return (
                        <li key={`${entry.at}-${idx}`} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
                          <span className={`inline-flex items-center px-1.5 py-0.2 rounded border text-[10px] font-bold ${eventBadge.cls}`}>
                            {eventBadge.label}
                          </span>
                          <span className="font-medium text-slate-700">{formatLoginTimestamp(entry.at)}</span>
                          <span className="text-slate-500">·</span>
                          <span className="font-mono text-[10px] text-slate-700">{entry.username || 'user'}</span>
                          <span className="text-slate-500">·</span>
                          <span className="text-slate-600">{entry.device || 'Unknown device'}</span>
                          {entry.detail && (
                            <span className="text-[10px] text-rose-700 truncate max-w-[260px]" title={entry.detail}>
                              — {entry.detail}
                            </span>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </details>
              )}
            </div>

            {/* App Crashes, Exit Reasons & Login Log */}
            <div
              data-testid="settings-user-diagnostics-panel"
              className="rounded-xl border border-slate-200 bg-white p-3.5 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-bold text-slate-800 text-xs">App Crashes, Exit Reasons &amp; Login Log</h3>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Unified timeline of User App logins, logouts, Android native crashes, OS exit reasons, and WebView JS errors ({userDiagnosticsTotal} total).
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      { id: 'all', label: 'All' },
                      { id: 'auth', label: 'Login / Logout' },
                      { id: 'crashes', label: 'Crashes & Exits' },
                    ] as const
                  ).map((tab) => {
                    const active = userDiagnosticsCategory === tab.id;
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        onClick={() => {
                          setUserDiagnosticsCategory(tab.id);
                          void fetchUserDiagnostics(tab.id);
                        }}
                        className={`px-2 py-1 rounded-md text-[11px] font-semibold border transition-colors cursor-pointer ${
                          active
                            ? 'bg-teal-600 text-white border-teal-600'
                            : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                        }`}
                      >
                        {tab.label}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    onClick={() => void fetchUserDiagnostics(userDiagnosticsCategory)}
                    disabled={userDiagnosticsLoading}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-50 text-slate-700 font-semibold text-[11px] transition-colors cursor-pointer"
                  >
                    <RefreshCw className={`w-3 h-3 ${userDiagnosticsLoading ? 'animate-spin' : ''}`} />
                    Refresh
                  </button>
                </div>
              </div>

              {userDiagnosticsError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] text-rose-700">
                  {userDiagnosticsError}
                </div>
              )}

              {userDiagnostics.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-3 py-5 text-center text-[11px] text-slate-500">
                  {userDiagnosticsLoading
                    ? 'Loading diagnostics...'
                    : 'No events recorded for this filter yet.'}
                </div>
              ) : (
                <div className="max-h-80 overflow-y-auto divide-y divide-slate-100 rounded-lg border border-slate-200">
                  {userDiagnostics.map((item) => {
                    const isExpanded = Boolean(expandedDiagnosticIds[item.id]);
                    const badge =
                      item.eventType === 'android_crash'
                        ? { label: 'Android Crash', cls: 'bg-red-100 text-red-800 border-red-300' }
                        : item.eventType === 'android_exit_reason'
                          ? { label: 'OS Exit Reason', cls: 'bg-orange-100 text-orange-800 border-orange-300' }
                          : item.eventType === 'android_task_removed'
                            ? { label: 'Swiped Away', cls: 'bg-amber-100 text-amber-800 border-amber-300' }
                            : item.eventType === 'webview_error'
                              ? { label: 'WebView Error', cls: 'bg-rose-100 text-rose-800 border-rose-300' }
                              : item.eventType === 'webview_unhandled_rejection'
                                ? { label: 'Unhandled Promise', cls: 'bg-rose-100 text-rose-800 border-rose-300' }
                                : item.eventType === 'logout'
                                  ? { label: 'Logged Out', cls: 'bg-slate-100 text-slate-700 border-slate-300' }
                                  : item.eventType === 'offline'
                                    ? { label: 'Offline', cls: 'bg-amber-100 text-amber-800 border-amber-200' }
                                    : { label: 'Logged In', cls: 'bg-emerald-100 text-emerald-700 border-emerald-200' };
                    const metaBits = [
                      item.device || 'Unknown device',
                      item.osVersion ? `OS ${item.osVersion}` : '',
                      item.appVersion ? `v${item.appVersion}` : '',
                    ].filter(Boolean);
                    return (
                      <div key={item.id} className="px-3 py-2 flex flex-col gap-1 bg-white hover:bg-slate-50/70">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedDiagnosticIds((prev) => ({
                              ...prev,
                              [item.id]: !prev[item.id],
                            }))
                          }
                          className="w-full text-left flex flex-wrap items-center justify-between gap-2 cursor-pointer"
                        >
                          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                            <span className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[10px] font-bold shrink-0 ${badge.cls}`}>
                              {badge.label}
                            </span>
                            <span className="font-semibold text-slate-800 text-[11px] truncate max-w-[340px]">
                              {item.reason || item.eventType}
                            </span>
                          </div>
                          <div className="flex items-center gap-2 text-[10px] text-slate-500 shrink-0">
                            <span className="tabular-nums">
                              {item.occurredAt ? formatLoginTimestamp(item.occurredAt) : '—'}
                            </span>
                            <span className="font-semibold text-teal-700">
                              {isExpanded ? 'Hide' : 'Details'}
                            </span>
                          </div>
                        </button>
                        <div className="text-[10px] text-slate-500 flex flex-wrap items-center gap-x-2 gap-y-0.5">
                          <span>{metaBits.join(' · ')}</span>
                          {item.username && (
                            <>
                              <span>·</span>
                              <span className="font-mono text-slate-600">{item.username}</span>
                            </>
                          )}
                        </div>
                        {isExpanded && (
                          <div className="mt-1.5 rounded-md border border-slate-200 bg-slate-950 text-slate-100 p-2.5 text-[10px] font-mono whitespace-pre-wrap break-words max-h-56 overflow-y-auto">
                            {item.detail || 'No stack trace or additional detail captured.'}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* User Account Credentials */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <h3 className="font-bold text-slate-800 text-xs">User Account Access (Phone-Scrubbed RBAC)</h3>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Grants access strictly to read-only Bookings (name, service, time, price), Availability, and Arrivals chat/calling. Requires admin <code>APP_PASSWORD</code> to be set.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={userEnabled}
                  aria-label="Enable User Login"
                  onClick={() => setUserEnabled(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${userEnabled ? 'bg-teal-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${userEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">User Username</label>
                  <input
                    type="text"
                    value={userUsername}
                    onChange={(e) => setUserUsername(e.target.value)}
                    placeholder="user"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">User Password</label>
                  <input
                    type="password"
                    value={userPassword}
                    onChange={(e) => setUserPassword(e.target.value)}
                    placeholder={hasUserPassword ? 'Saved securely — enter new password to rotate & revoke sessions' : 'Minimum 6 characters'}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
              </div>
            </div>

            {/* Arrival Window, Self-Service Cutoff & Alarm Chimes */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Check-In Opens Before Start (mins)</label>
                <input
                  type="number"
                  min={0}
                  max={240}
                  data-testid="arrival-window-before-input"
                  value={arrivalWindowBeforeMinutes}
                  onChange={(e) => setArrivalWindowBeforeMinutes(Number(e.target.value))}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Stay Open After Start (mins)</label>
                <input
                  type="number"
                  min={0}
                  max={240}
                  data-testid="arrival-window-after-input"
                  value={arrivalWindowAfterMinutes}
                  onChange={(e) => setArrivalWindowAfterMinutes(Number(e.target.value))}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Reschedule/Cancel Cutoff (mins)</label>
                <input
                  type="number"
                  min={0}
                  max={1440}
                  value={clientManageCutoffMinutes}
                  onChange={(e) => setClientManageCutoffMinutes(Number(e.target.value))}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">New Booking Chime Count</label>
                <input
                  type="number"
                  min={0}
                  max={10}
                  value={newBookingChimeCount}
                  onChange={(e) => setNewBookingChimeCount(Number(e.target.value))}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
              </div>
            </div>

            {/* User Audio Notification Quiet Rules */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col gap-3">
              <div>
                <h3 className="font-bold text-slate-800 text-xs">User Audio Notification Quiet Rules</h3>
                <p className="text-[10px] text-slate-500 mt-0.5">
                  Control when audible User App notifications play. Booking end alarms and manual admin alarms always ring.
                </p>
              </div>
              <div className="flex flex-col gap-2.5">
                <label className="flex items-start gap-2.5 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="notify-only-during-scheduled-hours-toggle"
                    checked={notifyOnlyDuringScheduledHours}
                    onChange={(e) => setNotifyOnlyDuringScheduledHours(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">
                    Only send audio notifications during scheduled work hours
                  </span>
                </label>

                <div className="flex flex-col gap-1 max-w-xs pl-6">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">
                    Start audio notifications before shift (mins)
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={240}
                    data-testid="audio-notify-before-shift-input"
                    value={audioNotifyBeforeShiftMinutes}
                    onChange={(e) => setAudioNotifyBeforeShiftMinutes(Number(e.target.value))}
                    disabled={!notifyOnlyDuringScheduledHours}
                    className="text-xs border border-slate-300 rounded-lg p-2 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500 disabled:opacity-50"
                  />
                  <span className="text-[10px] text-slate-500">
                    Starts this many minutes before scheduled work begins and stops when shift ends.
                  </span>
                </div>

                <label className="flex items-start gap-2.5 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="mute-audio-during-active-booking-toggle"
                    checked={muteAudioDuringActiveBooking}
                    onChange={(e) => setMuteAudioDuringActiveBooking(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">
                    Mute audio notifications while with a client (except booking end alarm)
                  </span>
                </label>
              </div>
            </div>

            {/* Programmable Demo Sandbox */}
            <DemoSandboxModal mode="inline" />

            {/* Test User Phone Notifications */}
            <div
              data-testid="settings-notification-test-panel"
              className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-bold text-slate-800 text-xs">Test User Phone Notifications</h3>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Trigger real [TEST] alerts to the User App phone without creating bookings or messaging clients.
                  </p>
                </div>
                <span
                  data-testid="test-notifications-connection-pill"
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[10px] font-bold border ${
                    testNotifUserOnline && testNotifActiveConnections > 0
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      : 'bg-amber-50 text-amber-800 border-amber-200'
                  }`}
                >
                  <span
                    className={`h-2 w-2 rounded-full ${
                      testNotifUserOnline && testNotifActiveConnections > 0
                        ? 'bg-emerald-500 animate-pulse'
                        : 'bg-amber-500'
                    }`}
                  />
                  {testNotifUserOnline && testNotifActiveConnections > 0
                    ? `User Phone Connected (${testNotifActiveConnections})`
                    : 'User Phone Offline'}
                </span>
              </div>

              {/* 1-Click Automated Guided Phone Test */}
              <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-xs font-bold text-indigo-950">Guided Phone Notification Test</div>
                  <p className="text-[10px] text-indigo-800/80 mt-0.5 leading-relaxed">
                    Asks Tori on her phone to start, then automatically walks through New Booking, Client Arrival, and End of Booking one by one and reports Pop-up Only vs Pop-up &amp; Audio Alarm.
                  </p>
                </div>
                <button
                  type="button"
                  data-testid="test-notifications-run-guided"
                  disabled={testNotifGuidedStarting || testNotifTriggering}
                  onClick={async () => {
                    setTestNotifGuidedStarting(true);
                    setTestNotifFeedback(null);
                    try {
                      const res = await startAdminGuidedNotificationTest();
                      setTestNotifActiveConnections(Number(res.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Boolean(res.userOnline));
                      const latest = await getAdminTestNotificationsStatus();
                      setTestNotifActiveConnections(Number(latest.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Boolean(latest.userOnline));
                      setTestNotifRuns(Array.isArray(latest.runs) ? latest.runs : []);
                      testNotifPollUntilRef.current = Date.now() + 180_000;
                      setTestNotifPollingActive(true);
                      setTestNotifFeedback({
                        type: 'success',
                        text: 'Sent Guided Test invite to Tori\u2019s phone. Watching live responses...',
                      });
                    } catch (err: any) {
                      setTestNotifFeedback({
                        type: 'error',
                        text: err?.message || 'Failed to start guided phone test.',
                      });
                    } finally {
                      setTestNotifGuidedStarting(false);
                    }
                  }}
                  className="shrink-0 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-xs font-bold shadow-sm transition-colors cursor-pointer"
                >
                  {testNotifGuidedStarting ? 'Starting Guided Test...' : 'Run Guided Phone Test'}
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <label className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="test-notif-toggle-new-booking"
                    checked={testNotifSelected.new_booking}
                    onChange={(e) =>
                      setTestNotifSelected((prev) => ({ ...prev, new_booking: e.target.checked }))
                    }
                    className="h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">New Booking</span>
                </label>

                <label className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="test-notif-toggle-customer-arrival"
                    checked={testNotifSelected.customer_arrival}
                    onChange={(e) =>
                      setTestNotifSelected((prev) => ({ ...prev, customer_arrival: e.target.checked }))
                    }
                    className="h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">Client Arrival</span>
                </label>

                <label className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="test-notif-toggle-booking-end"
                    checked={testNotifSelected.booking_end_warning}
                    onChange={(e) =>
                      setTestNotifSelected((prev) => ({ ...prev, booking_end_warning: e.target.checked }))
                    }
                    className="h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">End of Booking Time</span>
                </label>
              </div>

              <div className="flex flex-col gap-2 pt-1">
                <label className="flex items-start gap-2.5 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="test-notif-simulate-in-booking"
                    checked={testNotifSimulateInBooking}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setTestNotifSimulateInBooking(next);
                      setTestNotifBypassQuietRules(!next);
                    }}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">
                    In-Booking / Ongoing Booking (Simulate with client)
                    <span className="block text-[10px] font-normal text-slate-500">
                      Tests muting normal alerts during a booking while End of Booking Time still rings through.
                    </span>
                  </span>
                </label>

                <label className="flex items-start gap-2.5 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="test-notif-bypass-quiet-rules"
                    checked={testNotifBypassQuietRules}
                    onChange={(e) => setTestNotifBypassQuietRules(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                  />
                  <span className="text-xs font-medium text-slate-700">
                    Ignore Scheduled Off-Hours (Force Ring)
                    <span className="block text-[10px] font-normal text-slate-500">
                      Bypasses quiet hours so you can ring the phone on demand at any time.
                    </span>
                  </span>
                </label>
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  data-testid="test-notifications-trigger-selected"
                  disabled={
                    testNotifTriggering ||
                    (!testNotifSelected.new_booking &&
                      !testNotifSelected.customer_arrival &&
                      !testNotifSelected.booking_end_warning)
                  }
                  onClick={async () => {
                    const chosen: TestNotificationTriggerType[] = [];
                    if (testNotifSelected.new_booking) chosen.push('new_booking');
                    if (testNotifSelected.customer_arrival) chosen.push('customer_arrival');
                    if (testNotifSelected.booking_end_warning) chosen.push('booking_end_warning');
                    if (chosen.length === 0) return;
                    setTestNotifTriggering(true);
                    setTestNotifFeedback(null);
                    try {
                      const res = await triggerAdminTestNotifications({
                        triggers: chosen,
                        simulateInBooking: testNotifSimulateInBooking,
                        bypassQuietRules: testNotifBypassQuietRules,
                      });
                      setTestNotifActiveConnections(Number(res.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Boolean(res.userOnline));
                      const latest = await getAdminTestNotificationsStatus();
                      setTestNotifActiveConnections(Number(latest.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Boolean(latest.userOnline));
                      setTestNotifRuns(Array.isArray(latest.runs) ? latest.runs : []);
                      testNotifPollUntilRef.current = Date.now() + 30_000;
                      setTestNotifPollingActive(true);
                      setTestNotifFeedback({
                        type: 'success',
                        text: `Triggered ${chosen.length} test notification${chosen.length === 1 ? '' : 's'}. Watching live phone delivery...`,
                      });
                    } catch (err: any) {
                      setTestNotifFeedback({
                        type: 'error',
                        text: err?.message || 'Failed to trigger test notifications.',
                      });
                    } finally {
                      setTestNotifTriggering(false);
                    }
                  }}
                  className="px-3 py-1.5 rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white text-xs font-semibold transition-colors"
                >
                  {testNotifTriggering ? 'Triggering...' : 'Trigger Selected'}
                </button>

                <button
                  type="button"
                  data-testid="test-notifications-trigger-all"
                  disabled={testNotifTriggering}
                  onClick={async () => {
                    const allTriggers: TestNotificationTriggerType[] = [
                      'new_booking',
                      'customer_arrival',
                      'booking_end_warning',
                    ];
                    setTestNotifTriggering(true);
                    setTestNotifFeedback(null);
                    try {
                      const res = await triggerAdminTestNotifications({
                        triggers: allTriggers,
                        simulateInBooking: testNotifSimulateInBooking,
                        bypassQuietRules: testNotifBypassQuietRules,
                      });
                      setTestNotifActiveConnections(Number(res.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Boolean(res.userOnline));
                      const latest = await getAdminTestNotificationsStatus();
                      setTestNotifActiveConnections(Number(latest.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Boolean(latest.userOnline));
                      setTestNotifRuns(Array.isArray(latest.runs) ? latest.runs : []);
                      testNotifPollUntilRef.current = Date.now() + 30_000;
                      setTestNotifPollingActive(true);
                      setTestNotifFeedback({
                        type: 'success',
                        text: 'Triggered all 3 test notifications (New Booking, Client Arrival, End of Booking Time). Watching live phone delivery...',
                      });
                    } catch (err: any) {
                      setTestNotifFeedback({
                        type: 'error',
                        text: err?.message || 'Failed to trigger all test notifications.',
                      });
                    } finally {
                      setTestNotifTriggering(false);
                    }
                  }}
                  className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-xs font-semibold transition-colors"
                >
                  Trigger All
                </button>

                <button
                  type="button"
                  data-testid="test-notifications-silence"
                  disabled={testNotifSilencing}
                  onClick={async () => {
                    setTestNotifSilencing(true);
                    setTestNotifFeedback(null);
                    try {
                      const res = await silenceUserPhoneAlarm();
                      setTestNotifActiveConnections(Number(res.activeUserConnections ?? 0));
                      setTestNotifUserOnline(Number(res.activeUserConnections ?? 0) > 0);
                      setTestNotifFeedback({
                        type: 'success',
                        text: 'Sent silence command to User App phone.',
                      });
                    } catch (err: any) {
                      setTestNotifFeedback({
                        type: 'error',
                        text: err?.message || 'Failed to silence phone alarm.',
                      });
                    } finally {
                      setTestNotifSilencing(false);
                    }
                  }}
                  className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 disabled:opacity-50 text-white text-xs font-semibold transition-colors"
                >
                  {testNotifSilencing ? 'Silencing...' : 'Silence Phone Alarm'}
                </button>
              </div>

              {testNotifFeedback && (
                <div
                  className={`text-[11px] font-medium px-3 py-2 rounded-lg border ${
                    testNotifFeedback.type === 'success'
                      ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                      : 'bg-rose-50 text-rose-800 border-rose-200'
                  }`}
                >
                  {testNotifFeedback.text}
                </div>
              )}

              {/* Live Phone Delivery & Trigger Indicator List */}
              <div className="flex flex-col gap-1.5 pt-1">
                <div className="flex items-center justify-between">
                  <span className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">
                    Live Phone Delivery &amp; Trigger Status
                  </span>
                  {testNotifPollingActive && (
                    <span className="text-[10px] text-teal-700 font-medium">
                      Live polling every 2s...
                    </span>
                  )}
                </div>

                {testNotifRuns.length === 0 ? (
                  <p className="text-[11px] text-slate-400 italic">
                    No test notifications triggered yet.
                  </p>
                ) : (
                  <div className="flex flex-col gap-1.5 max-h-60 overflow-y-auto pr-1">
                    {testNotifRuns.map((run) => {
                      const labelMap: Record<string, string> = {
                        test_notification_invite: 'Guided Test Invite',
                        guided_voice_tour_invite: "Rachel's Guided Voice Tour",
                        new_booking: 'New Booking',
                        customer_arrival: 'Client Arrival',
                        booking_end_warning: 'End of Booking Time',
                        arrival_message: 'Client Message',
                        appointment_assistant_alert: 'Appointment Assistant',
                      };
                      const eventLabel = labelMap[run.eventType] || run.eventType;
                      const formatTs = (iso: string | null) => {
                        if (!iso) return '';
                        const d = new Date(iso);
                        return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString();
                      };

                      let dotClass = 'bg-amber-400';
                      let statusText = 'Sent — Waiting for Phone...';
                      let statusTextClass = 'text-slate-600';
                      let tsText = formatTs(run.createdAt);

                      if (run.status === 'declined_by_user') {
                        dotClass = 'bg-rose-500';
                        statusText = 'Declined by User (Not Now)';
                        statusTextClass = 'text-rose-700 font-bold';
                        tsText = formatTs(run.acknowledgedAt || run.deliveredAt || run.createdAt);
                      } else if (run.status === 'cancelled_by_decline') {
                        dotClass = 'bg-slate-300';
                        statusText = 'Skipped (Declined)';
                        statusTextClass = 'text-slate-500 font-medium';
                        tsText = formatTs(run.createdAt);
                      } else if (run.status === 'queued') {
                        dotClass = 'bg-slate-300';
                        statusText = 'Queued (Next Step)';
                        statusTextClass = 'text-slate-500 font-medium';
                        tsText = formatTs(run.createdAt);
                      } else if (run.ackMode === 'popup_and_audio') {
                        dotClass = 'bg-emerald-500 ring-2 ring-emerald-200';
                        statusText = 'Confirmed: Pop-up & Audio Alarm';
                        statusTextClass = 'text-emerald-700 font-bold';
                        tsText = formatTs(run.acknowledgedAt || run.deliveredAt || run.createdAt);
                      } else if (run.ackMode === 'popup_only') {
                        dotClass = 'bg-amber-500 ring-2 ring-amber-200';
                        statusText = 'Confirmed: Pop-up Only (No Audio)';
                        statusTextClass = 'text-amber-700 font-bold';
                        tsText = formatTs(run.acknowledgedAt || run.deliveredAt || run.createdAt);
                      } else if (run.ackMode === 'accepted') {
                        dotClass = 'bg-emerald-500';
                        statusText = 'Accepted — Test Running';
                        statusTextClass = 'text-emerald-700 font-semibold';
                        tsText = formatTs(run.acknowledgedAt || run.deliveredAt || run.createdAt);
                      } else if (run.status === 'acknowledged_on_phone') {
                        dotClass = 'bg-emerald-500 ring-2 ring-emerald-200 animate-pulse';
                        statusText = 'Triggered & Acknowledged on Phone';
                        statusTextClass = 'text-emerald-700 font-bold';
                        tsText = formatTs(run.acknowledgedAt || run.deliveredAt || run.createdAt);
                      } else if (run.status === 'delivered_to_phone') {
                        dotClass = 'bg-blue-500 animate-pulse';
                        statusText = 'Delivered to Phone (Awaiting Tap)';
                        statusTextClass = 'text-blue-700 font-semibold';
                        tsText = formatTs(run.deliveredAt || run.createdAt);
                      } else if (run.status === 'suppressed') {
                        dotClass = 'bg-amber-500';
                        statusText = `Suppressed by Quiet Rule (${run.suppressionReason || 'quiet_policy'})`;
                        statusTextClass = 'text-amber-700 font-semibold';
                        tsText = formatTs(run.createdAt);
                      }

                      return (
                        <div
                          key={run.id}
                          data-testid={`test-notif-run-${run.eventType}`}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${dotClass}`} />
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-semibold text-slate-800">{eventLabel}</span>
                                {run.stepIndex != null && run.stepTotal != null && (
                                  <span className="px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 text-[9px] font-bold">
                                    {run.stepIndex === 0 ? 'Invite' : `Step ${run.stepIndex}/${run.stepTotal}`}
                                  </span>
                                )}
                                {run.simulateInBooking && (
                                  <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[9px] font-semibold">
                                    Simulated In-Booking
                                  </span>
                                )}
                                {run.bypassQuietRules && !run.sequenceId && (
                                  <span className="px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 text-[9px] font-semibold">
                                    Force Ring
                                  </span>
                                )}
                              </div>
                              <div className={`text-[10px] ${statusTextClass}`}>{statusText}</div>
                            </div>
                          </div>
                          {tsText && (
                            <span className="text-[10px] text-slate-400 font-mono shrink-0">
                              {tsText}
                            </span>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* Client Arrival Instructions, Maps & Initial Chat Message */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col gap-3">
              <div>
                <h3 className="font-bold text-slate-800 text-xs">Client Arrival Instructions &amp; Welcome Message</h3>
                <p className="text-[10px] text-slate-500 mt-0.5">
                  Displayed on the pre-arrival screen and sent automatically as the initial chat message when the client checks in.
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Arrival Address</label>
                  <textarea
                    rows={2}
                    value={arrivalAddress}
                    onChange={(e) => setArrivalAddress(e.target.value)}
                    placeholder="e.g. 123 Murray Street, Hobart TAS 7000"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Parking Instructions</label>
                  <textarea
                    rows={2}
                    value={arrivalParkingInstructions}
                    onChange={(e) => setArrivalParkingInstructions(e.target.value)}
                    placeholder="e.g. Free 2-hour street parking on Murray St or nearby car park."
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Google Maps URL (Optional)</label>
                <input
                  type="url"
                  value={arrivalGoogleMapsUrl}
                  onChange={(e) => setArrivalGoogleMapsUrl(e.target.value)}
                  placeholder="https://maps.google.com/?q=..."
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
                <p className="text-[10px] text-slate-400">
                  Leave blank to auto-generate a Google Maps link from Arrival Address.
                </p>
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Initial Arrival Chat Message</label>
                <textarea
                  rows={2}
                  value={arrivalWelcomeMessage}
                  onChange={(e) => setArrivalWelcomeMessage(e.target.value)}
                  placeholder={DEFAULT_ARRIVAL_WELCOME_MESSAGE}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
              </div>
            </div>

            {/* Parking Image */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                {hasParkingImage && parkingImageUrl && !parkingImageLoadFailed ? (
                  <img
                    src={getParkingImageUrl(parkingImageUrl)}
                    alt="Parking preview"
                    onError={() => setParkingImageLoadFailed(true)}
                    className="w-20 h-20 aspect-square shrink-0 rounded-xl object-cover border border-slate-200 bg-white"
                  />
                ) : (
                  <div className="w-20 h-20 aspect-square shrink-0 rounded-xl border border-dashed border-slate-300 bg-white flex items-center justify-center text-[10px] font-semibold text-slate-400 text-center px-1">
                    No image
                  </div>
                )}
                <div className="min-w-0">
                  <h3 className="font-bold text-slate-800 text-xs">Parking Image</h3>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Shown as a square photo below Parking Instructions on the client pre-arrival page. Accepts JPG, PNG, or WebP.
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <input
                  id="parking-image-file-input"
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  disabled={uploadingParkingImage || deletingParkingImage}
                  onChange={handleParkingImageUpload}
                  className="sr-only"
                />
                <label
                  htmlFor="parking-image-file-input"
                  data-testid="parking-image-upload-btn"
                  className={`flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 px-3 py-2 text-xs font-bold text-white ${uploadingParkingImage || deletingParkingImage ? 'pointer-events-none opacity-50' : 'cursor-pointer'}`}
                >
                  {uploadingParkingImage ? (
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <UploadCloud className="w-3.5 h-3.5" />
                  )}
                  {uploadingParkingImage ? 'Uploading...' : 'Upload Parking Image'}
                </label>
                {hasParkingImage && (
                  <button
                    type="button"
                    data-testid="parking-image-delete-btn"
                    disabled={uploadingParkingImage || deletingParkingImage}
                    onClick={handleParkingImageDelete}
                    className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-50 px-3 py-2 text-xs font-bold text-slate-700 cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5 text-slate-500" />
                    {deletingParkingImage ? 'Removing...' : 'Remove'}
                  </button>
                )}
              </div>
            </div>

            {/* Offline Android SMS Alarm Triggers */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Offline Trigger SMS Sender Numbers (one per line)</label>
                <textarea
                  rows={3}
                  value={arrivalTriggerSmsNumbersText}
                  onChange={(e) => setArrivalTriggerSmsNumbersText(e.target.value)}
                  placeholder={'+61400000000\n0412345678'}
                  className="text-xs font-mono border border-slate-300 rounded-lg p-2.5 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
                <p className="text-[10px] text-slate-400">Android shell wakes and fires the 100%-volume alarm even offline when an SMS arrives from these numbers.</p>
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Offline Trigger SMS Keywords (optional, one per line)</label>
                <textarea
                  rows={3}
                  value={arrivalTriggerSmsKeywordsText}
                  onChange={(e) => setArrivalTriggerSmsKeywordsText(e.target.value)}
                  placeholder={'ARRIVAL ALERT\nCUSTOMER ARRIVED'}
                  className="text-xs font-mono border border-slate-300 rounded-lg p-2.5 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-teal-500"
                />
                <p className="text-[10px] text-slate-400">Leave blank to trigger on any SMS from the configured trigger sender numbers above.</p>
              </div>
            </div>

            {/* Voice-Activated Offline Deterrence Alert */}
            <div className="rounded-xl border border-rose-200 bg-rose-50/40 p-4 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <h3 className="font-bold text-slate-800 text-xs">Voice-Activated Offline Deterrence Alert</h3>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Listens offline for the trigger phrase and speaks two deterrence messages aloud via Android TTS.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={voiceTriggerEnabled}
                  aria-label="Enable Voice-Activated Offline Deterrence Alert"
                  data-testid="settings-voice-trigger-enabled"
                  onClick={() => setVoiceTriggerEnabled(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${voiceTriggerEnabled ? 'bg-rose-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${voiceTriggerEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>

              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Trigger Phrase</label>
                <input
                  type="text"
                  data-testid="settings-voice-trigger-phrase"
                  value={voiceTriggerPhrase}
                  onChange={(e) => setVoiceTriggerPhrase(e.target.value)}
                  placeholder="emergency"
                  className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-rose-500"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Deterrence Message 1</label>
                  <textarea
                    rows={2}
                    data-testid="settings-voice-trigger-message-1"
                    value={voiceTriggerMessage1}
                    onChange={(e) => setVoiceTriggerMessage1(e.target.value)}
                    placeholder={DEFAULT_VOICE_TRIGGER_MESSAGE_1}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-rose-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Deterrence Message 2</label>
                  <textarea
                    rows={2}
                    data-testid="settings-voice-trigger-message-2"
                    value={voiceTriggerMessage2}
                    onChange={(e) => setVoiceTriggerMessage2(e.target.value)}
                    placeholder={DEFAULT_VOICE_TRIGGER_MESSAGE_2}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-rose-500"
                  />
                </div>
              </div>
            </div>

            {/* Anonymized WebRTC Voice Calling & TURN CGNAT Relay */}
            <div className="rounded-xl border border-teal-200 bg-teal-50/40 p-4 flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <PhoneCall className="w-4 h-4 text-teal-700" />
                  <div>
                    <h3 className="font-bold text-slate-800 text-xs">Arrival Chat, Voice Calling &amp; TURN Relay</h3>
                    <p className="text-[10px] text-slate-500">Chat and calling unlock automatically once the client checks in and stay open for the configured duration after start.</p>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-4">
                  <label className="flex items-center gap-2 text-xs font-bold text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      data-testid="arrival-chat-enabled-toggle"
                      checked={arrivalChatEnabled}
                      onChange={(e) => setArrivalChatEnabled(e.target.checked)}
                      className="h-4 w-4 accent-teal-600"
                    />
                    Enable Arrival Chat
                  </label>
                  <label className="flex items-center gap-2 text-xs font-bold text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={voiceCallEnabled}
                      onChange={(e) => setVoiceCallEnabled(e.target.checked)}
                      className="h-4 w-4 accent-teal-600"
                    />
                    Enable Voice Calling
                  </label>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">STUN Server URLs (one per line)</label>
                  <textarea
                    rows={2}
                    value={webrtcStunUrlsText}
                    onChange={(e) => setWebrtcStunUrlsText(e.target.value)}
                    placeholder={'stun:stun.l.google.com:19302\nstun:stun.cloudflare.com:3478'}
                    className="text-xs font-mono border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">TURN / TURNS Relay URLs (one per line)</label>
                  <textarea
                    rows={2}
                    value={webrtcTurnUrlsText}
                    onChange={(e) => setWebrtcTurnUrlsText(e.target.value)}
                    placeholder={'turn:turn.example.com:3478?transport=udp\nturns:turn.example.com:443?transport=tcp'}
                    className="text-xs font-mono border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">TURN Username</label>
                  <input
                    type="text"
                    value={webrtcTurnUsername}
                    onChange={(e) => setWebrtcTurnUsername(e.target.value)}
                    placeholder="Optional TURN username"
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">TURN Credential / Password</label>
                    {hasTurnCredential && (
                      <button
                        type="button"
                        onClick={() => void handleSaveUserApp(true)}
                        className="text-[9px] font-bold text-rose-600 hover:underline cursor-pointer"
                      >
                        Clear credential
                      </button>
                    )}
                  </div>
                  <input
                    type="password"
                    value={webrtcTurnCredential}
                    onChange={(e) => setWebrtcTurnCredential(e.target.value)}
                    placeholder={hasTurnCredential ? 'Saved securely — enter only to replace' : 'Optional TURN credential'}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-500"
                  />
                </div>
              </div>

              <div className="flex items-start justify-between gap-3 rounded-lg border border-teal-200 bg-white p-3">
                <div>
                  <p className="font-bold text-slate-800 text-xs">Force TURN Relay (`webrtcForceRelay`)</p>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Configure TURN/TURNS URLs (including <code>turns:...:443?transport=tcp</code>) and enable <code>webrtcForceRelay</code> to traverse mobile 4G/5G CGNAT and mask peer IP addresses between user and client devices.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={webrtcForceRelay}
                  aria-label="Force TURN Relay"
                  onClick={() => setWebrtcForceRelay(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${webrtcForceRelay ? 'bg-teal-600' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${webrtcForceRelay ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>
            </div>

            {/* Autonomous Appointment Management */}
            <div
              data-testid="settings-appointment-workflow-card"
              className="rounded-xl border border-amber-200 bg-amber-50/40 p-4 flex flex-col gap-3"
            >
              <div className="flex items-center justify-between gap-3">
                <div>
                  <h3 className="font-bold text-slate-800 text-xs">Autonomous Appointment Management</h3>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Automatically monitor late arrivals, send client follow-ups, evaluate late reschedules, and escalate conflicts to the Appointment Assistant.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={appointmentWorkflowEnabled}
                  aria-label="Enable Autonomous Appointment Management"
                  data-testid="settings-appointment-workflow-enabled"
                  onClick={() => setAppointmentWorkflowEnabled(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${appointmentWorkflowEnabled ? 'bg-amber-500' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${appointmentWorkflowEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>

              <div className="flex items-center justify-between gap-3 rounded-lg border border-amber-200/80 bg-white px-3 py-2.5">
                <div>
                  <h4 className="font-bold text-slate-800 text-xs">User Assistant AI Responses</h4>
                  <p className="text-[10px] text-slate-500 mt-0.5">
                    Allow the User App to receive AI replies on the Assistant page. When off, the Assistant page stays visible but AI responses are disabled.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={userAssistantAiEnabled}
                  aria-label="User Assistant AI Responses"
                  data-testid="settings-user-assistant-ai-enabled"
                  onClick={() => setUserAssistantAiEnabled(prev => !prev)}
                  className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${userAssistantAiEnabled ? 'bg-amber-500' : 'bg-slate-300'}`}
                >
                  <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${userAssistantAiEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Grace Period (mins)</label>
                  <input
                    type="number"
                    min={1}
                    max={60}
                    data-testid="settings-appointment-grace-minutes"
                    value={appointmentGraceMinutes}
                    onChange={(e) => setAppointmentGraceMinutes(Number(e.target.value))}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-amber-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Follow-up Interval (mins)</label>
                  <input
                    type="number"
                    min={2}
                    max={60}
                    data-testid="settings-appointment-followup-interval"
                    value={appointmentFollowupIntervalMinutes}
                    onChange={(e) => setAppointmentFollowupIntervalMinutes(Number(e.target.value))}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-amber-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Max Follow-ups</label>
                  <input
                    type="number"
                    min={1}
                    max={5}
                    data-testid="settings-appointment-max-followups"
                    value={appointmentMaxFollowups}
                    onChange={(e) => setAppointmentMaxFollowups(Number(e.target.value))}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-amber-500"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">No-Show Threshold (mins)</label>
                  <input
                    type="number"
                    min={5}
                    max={120}
                    data-testid="settings-appointment-noshow-threshold"
                    value={appointmentNoShowThresholdMinutes}
                    onChange={(e) => setAppointmentNoShowThresholdMinutes(Number(e.target.value))}
                    className="text-xs border border-slate-300 rounded-lg p-2.5 bg-white focus:outline-none focus:ring-2 focus:ring-amber-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <label className="flex items-start gap-2 rounded-lg border border-amber-200/80 bg-white p-2.5 text-xs font-bold text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="settings-appointment-ignore-buffer"
                    checked={appointmentIgnoreBufferOnLateReschedule}
                    onChange={(e) => setAppointmentIgnoreBufferOnLateReschedule(e.target.checked)}
                    className="mt-0.5 h-4 w-4 accent-amber-500 shrink-0"
                  />
                  <span>
                    Ignore Buffer on Late Reschedule
                    <span className="block text-[10px] font-normal text-slate-500 mt-0.5">
                      Allow late shift into post-booking buffer if no booking collides.
                    </span>
                  </span>
                </label>

                <label className="flex items-start gap-2 rounded-lg border border-amber-200/80 bg-white p-2.5 text-xs font-bold text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="settings-appointment-auto-reschedule"
                    checked={appointmentAutoRescheduleEnabled}
                    onChange={(e) => setAppointmentAutoRescheduleEnabled(e.target.checked)}
                    className="mt-0.5 h-4 w-4 accent-amber-500 shrink-0"
                  />
                  <span>
                    Auto-Reschedule Enabled
                    <span className="block text-[10px] font-normal text-slate-500 mt-0.5">
                      Automatically shift appointment when client ETA fits cleanly.
                    </span>
                  </span>
                </label>

                <label className="flex items-start gap-2 rounded-lg border border-amber-200/80 bg-white p-2.5 text-xs font-bold text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    data-testid="settings-appointment-escalate-conflict"
                    checked={appointmentEscalateOnConflict}
                    onChange={(e) => setAppointmentEscalateOnConflict(e.target.checked)}
                    className="mt-0.5 h-4 w-4 accent-amber-500 shrink-0"
                  />
                  <span>
                    Escalate on Conflict
                    <span className="block text-[10px] font-normal text-slate-500 mt-0.5">
                      Alert the provider in Assistant chat when a reschedule collides.
                    </span>
                  </span>
                </label>
              </div>

              {/* Full Assistant Simulation */}
              <div
                data-testid="settings-assistant-simulation-panel"
                className="mt-1 rounded-xl border border-amber-200 bg-white p-3.5 flex flex-col gap-3"
              >
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
                  <div>
                    <h4 className="font-bold text-slate-800 text-xs">Full Assistant Simulation</h4>
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      Runs the real workflow engine + live OpenAI across all 6 core scenarios in an isolated in-memory sandbox (0 real SMS, 0 Google Calendar calls, 0 phone alerts).
                    </p>
                  </div>
                  <button
                    type="button"
                    data-testid="run-assistant-simulation-button"
                    disabled={runningAssistantSimulation}
                    onClick={async () => {
                      setRunningAssistantSimulation(true);
                      setAssistantSimulationError(null);
                      try {
                        const res = await runAdminAssistantSimulation();
                        setAssistantSimulationResult(res);
                        const initialExpanded: Record<string, boolean> = {};
                        for (const sc of res.scenarios) {
                          initialExpanded[sc.id] = !sc.passed;
                        }
                        setExpandedSimScenarios(initialExpanded);
                      } catch (err) {
                        setAssistantSimulationError(
                          err instanceof Error ? err.message : 'Assistant simulation failed.'
                        );
                      } finally {
                        setRunningAssistantSimulation(false);
                      }
                    }}
                    className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-bold bg-amber-600 hover:bg-amber-700 disabled:opacity-60 text-white shadow-sm transition-colors cursor-pointer shrink-0"
                  >
                    {runningAssistantSimulation ? (
                      <>
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                        Running 6 live AI scenarios (~15–30s)...
                      </>
                    ) : (
                      <>
                        <Play className="w-3.5 h-3.5" />
                        Go — Run Full Simulation
                      </>
                    )}
                  </button>
                </div>

                {assistantSimulationError && (
                  <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 shrink-0" />
                    <span>{assistantSimulationError}</span>
                  </div>
                )}

                {assistantSimulationResult && (
                  <div className="flex flex-col gap-2.5">
                    <div
                      data-testid="assistant-simulation-scorecard"
                      className={`rounded-lg border px-3 py-2 flex items-center justify-between gap-2 text-xs font-bold ${
                        assistantSimulationResult.overallPassed
                          ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                          : 'border-rose-200 bg-rose-50 text-rose-800'
                      }`}
                    >
                      <span className="inline-flex items-center gap-1.5">
                        {assistantSimulationResult.overallPassed ? (
                          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
                        ) : (
                          <XCircle className="w-4 h-4 text-rose-600 shrink-0" />
                        )}
                        {assistantSimulationResult.passedCount} / {assistantSimulationResult.totalCount} Scenarios Passed
                      </span>
                      <span className="text-[10px] font-semibold opacity-80 inline-flex items-center gap-1">
                        <Clock className="w-3 h-3" />
                        {(assistantSimulationResult.durationMs / 1000).toFixed(1)}s
                      </span>
                    </div>

                    <div className="flex flex-col gap-2">
                      {assistantSimulationResult.scenarios.map((scenario) => {
                        const isExpanded = Boolean(expandedSimScenarios[scenario.id]);
                        return (
                          <div
                            key={scenario.id}
                            data-testid={`assistant-simulation-scenario-${scenario.id}`}
                            className="rounded-lg border border-slate-200 bg-slate-50/60 overflow-hidden"
                          >
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedSimScenarios((prev) => ({
                                  ...prev,
                                  [scenario.id]: !prev[scenario.id],
                                }))
                              }
                              className="w-full px-3 py-2 flex items-start justify-between gap-2 text-left hover:bg-slate-100/70 transition-colors cursor-pointer"
                            >
                              <div className="flex items-start gap-2 min-w-0">
                                <span
                                  className={`mt-0.5 inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-extrabold uppercase shrink-0 ${
                                    scenario.passed
                                      ? 'bg-emerald-100 text-emerald-800'
                                      : 'bg-rose-100 text-rose-800'
                                  }`}
                                >
                                  {scenario.passed ? 'PASS' : 'FAIL'}
                                </span>
                                <div className="min-w-0">
                                  <div className="text-xs font-bold text-slate-800">{scenario.title}</div>
                                  <div className="text-[10px] text-slate-500 mt-0.5">{scenario.summary}</div>
                                </div>
                              </div>
                              {isExpanded ? (
                                <ChevronUp className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
                              ) : (
                                <ChevronDown className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
                              )}
                            </button>

                            {isExpanded && (
                              <div className="border-t border-slate-200 bg-white px-3 py-2.5 flex flex-col gap-2.5">
                                <div className="flex flex-col gap-1">
                                  <div className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                                    Verified Assertions
                                  </div>
                                  {scenario.checks.map((chk, idx) => (
                                    <div key={idx} className="flex items-start gap-1.5 text-[11px]">
                                      {chk.passed ? (
                                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0 mt-0.5" />
                                      ) : (
                                        <XCircle className="w-3.5 h-3.5 text-rose-600 shrink-0 mt-0.5" />
                                      )}
                                      <div className="min-w-0">
                                        <span className={chk.passed ? 'font-semibold text-slate-700' : 'font-semibold text-rose-700'}>
                                          {chk.label}
                                        </span>
                                        {chk.detail && (
                                          <span className="text-[10px] text-slate-500 ml-1.5">({chk.detail})</span>
                                        )}
                                      </div>
                                    </div>
                                  ))}
                                </div>

                                {scenario.transcript.length > 0 && (
                                  <div className="flex flex-col gap-1.5">
                                    <div className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                                      Sandbox Transcript
                                    </div>
                                    <div className="flex flex-col gap-1.5">
                                      {scenario.transcript.map((entry, idx) => {
                                        const badgeClass =
                                          entry.kind === 'client_sms'
                                            ? 'bg-sky-50 border-sky-200 text-slate-800'
                                            : entry.kind === 'ai_sms'
                                              ? 'bg-emerald-50 border-emerald-200 text-slate-800'
                                              : entry.kind === 'tori_chat'
                                                ? 'bg-indigo-50 border-indigo-200 text-slate-800'
                                                : entry.kind === 'calendar'
                                                  ? 'bg-amber-50 border-amber-200 text-amber-900'
                                                  : 'bg-slate-50 border-slate-200 text-slate-700';
                                        return (
                                          <div
                                            key={idx}
                                            className={`rounded-lg border px-2.5 py-1.5 text-[11px] ${badgeClass}`}
                                          >
                                            <div className="flex items-center justify-between gap-2 text-[10px] font-bold opacity-80">
                                              <span>{entry.speaker}</span>
                                              {entry.at && <span>{entry.at}</span>}
                                            </div>
                                            <div className="mt-0.5 whitespace-pre-wrap leading-snug">{entry.text}</div>
                                          </div>
                                        );
                                      })}
                                    </div>
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        </details>

        {/* Custom Q&A Rules Card */}
        <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
          <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <MessageSquare className="w-5 h-5 text-indigo-600" />
              <h2 className="font-bold text-slate-800 text-sm">Custom Q&A Rules Engine</h2>
            </div>
            <span className="text-[10px] bg-indigo-100 text-indigo-800 font-extrabold px-2 py-0.5 rounded-full">
              {qaRules.length} Active Rules
            </span>
          </summary>

          <div className="p-5 flex flex-col gap-4 font-sans">
            <p className="text-[10px] text-slate-500 -mt-1 leading-normal">
              Define trigger phrases to automatically catch user queries and return exact, static replies immediately (bypassing OpenAI).
            </p>

            {/* List of current Q&A rules */}
            <div className="border border-slate-150 rounded-xl divide-y divide-slate-150 overflow-hidden bg-slate-50/30">
              {qaRules.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-400 font-medium">
                  No Q&A rules defined yet. Create your first rule below.
                </div>
              ) : (
                qaRules.map((rule) => (
                  <div key={rule.id} className="p-3 flex justify-between items-start gap-4 hover:bg-slate-50 transition-colors">
                    <div className="flex flex-col gap-1">
                      <span className="font-bold text-slate-800 text-xs flex items-center gap-1.5">
                        🔍 Trigger: <span className="font-mono bg-slate-200 text-slate-700 px-1.5 py-0.5 rounded text-[10px]">{rule.trigger}</span>
                      </span>
                      <p className="text-[10px] text-slate-500 leading-relaxed font-sans">{rule.reply}</p>
                    </div>
                    <button
                      onClick={() => handleDeleteQaRule(rule.id)}
                      className="p-1 hover:bg-rose-100 rounded text-rose-600 transition-colors cursor-pointer shrink-0"
                      title="Delete rule"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ))
              )}
            </div>

            {/* Add QA Rule form */}
            <form onSubmit={handleAddQaRule} className="p-4 bg-slate-50 border border-slate-200 rounded-xl flex flex-col gap-3">
              <h4 className="font-bold text-slate-700 text-xs flex items-center gap-1">
                <Plus className="w-3.5 h-3.5 text-slate-400" />
                Add New Q&A Rule
              </h4>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Trigger Phrase (Case-Insensitive)</label>
                <input
                  type="text"
                  value={newRuleTrigger}
                  onChange={(e) => setNewRuleTrigger(e.target.value)}
                  placeholder="e.g. pricing, massage link, address"
                  className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  required
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Static Reply Text</label>
                <textarea
                  value={newRuleReply}
                  onChange={(e) => setNewRuleReply(e.target.value)}
                  placeholder="Type the exact reply Tori should send immediately when this trigger phrase is detected..."
                  rows={2}
                  className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                  required
                />
              </div>
              <div className="flex justify-end">
                <button
                  type="submit"
                  className="bg-slate-800 hover:bg-slate-700 text-white font-bold text-[11px] px-3.5 py-1.5 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent"
                >
                  Add Rule to List
                </button>
              </div>
            </form>

            {/* Save QA Rules control */}
            <div className="flex justify-end pt-2 border-t border-slate-150">
              <button
                onClick={handleSaveQaRules}
                disabled={savingQaRules}
                className="bg-indigo-600 hover:bg-indigo-700 text-white font-bold text-xs px-4 py-2.5 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent"
              >
                {savingQaRules ? 'Saving Rules list...' : 'Save Q&A Rules'}
              </button>
            </div>

          </div>
        </details>

        {/* First Contact Auto-Responder Card */}
        <details name="settings-sections" className="settings-section bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
          <summary className="p-3 sm:p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-3">
            <div className="flex items-center gap-2">
              <MessageSquare className="w-5 h-5 text-emerald-600" />
              <div>
                <h2 className="font-bold text-slate-800 text-sm">First Contact Auto-Responder</h2>
                <p className="text-[10px] text-slate-500">Send one fixed greeting before normal AI replies begin.</p>
              </div>
            </div>
          </summary>

          <div className="p-5 flex flex-col gap-5 font-sans">
            {(['primary'] as const).map((key) => {
              const account = firstContactConfig.accounts[key];
              const label = firstContactConfig.labels[key];
              return (
                <section key={key} className="rounded-xl border border-slate-200 bg-slate-50/40 p-4">
                  <div className="mb-4 flex items-center justify-between gap-3">
                    <div>
                      <h3 className="text-sm font-extrabold text-slate-800">{label}</h3>
                      <p className="text-[10px] text-slate-500">Single SMS account</p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-label={`Enable ${label} first-contact reply`}
                      aria-checked={account.enabled}
                      onClick={() => updateFirstContactAccount(key, { enabled: !account.enabled })}
                      className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${account.enabled ? 'bg-emerald-500' : 'bg-slate-300'}`}
                    >
                      <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${account.enabled ? 'translate-x-5' : 'translate-x-0'}`} />
                    </button>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-[180px_180px_1fr] gap-4">
                    <div className="flex flex-col gap-1.5">
                      <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Quiet Period</label>
                      <div className="flex items-center gap-2">
                        <input
                          type="number"
                          min={1}
                          max={3650}
                          value={account.cooldownDays}
                          onChange={(event) => updateFirstContactAccount(key, { cooldownDays: Number(event.target.value) })}
                          className="w-24 text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-emerald-500 bg-white"
                        />
                        <span className="text-xs font-semibold text-slate-600">days</span>
                      </div>
                      <p className="text-[10px] text-slate-400">Send again only after this many quiet days on this SMS line.</p>
                    </div>

                    <div className="flex flex-col gap-1.5">
                      <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">Response Delay</label>
                      <div className="flex items-center gap-2">
                        <input
                          type="number"
                          min={0}
                          max={3600}
                          value={account.delaySeconds}
                          onChange={(event) => updateFirstContactAccount(key, { delaySeconds: Number(event.target.value) })}
                          className="w-24 text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-emerald-500 bg-white"
                        />
                        <span className="text-xs font-semibold text-slate-600">seconds</span>
                      </div>
                      <p className="text-[10px] text-slate-400">Wait before sending this line's greeting.</p>
                    </div>

                    <div className="flex flex-col gap-1.5">
                      <label className="text-[10px] font-bold text-slate-600 uppercase tracking-wider">{label} Fixed Reply</label>
                      <textarea
                        value={account.message}
                        onChange={(event) => updateFirstContactAccount(key, { message: event.target.value })}
                        rows={4}
                        maxLength={1600}
                        placeholder={`Type the exact first reply for ${label}...`}
                        className="text-xs border border-slate-300 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-emerald-500 bg-white"
                      />
                      <p className="text-[10px] text-slate-400">Sent instead of an AI reply for the first message on this line.</p>
                    </div>
                  </div>
                </section>
              );
            })}

            <div className="flex justify-end border-t border-slate-200 pt-4">
              <button
                type="button"
                onClick={handleSaveFirstContact}
                disabled={savingFirstContact}
                className="bg-emerald-600 hover:bg-emerald-700 disabled:opacity-40 text-white font-bold text-xs px-4 py-2.5 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent"
              >
                {savingFirstContact ? 'Saving...' : 'Save First Contact Reply'}
              </button>
            </div>
          </div>
        </details>

        {/* Document Editor & Moderation Modal */}
        {activeEditFile && (
          <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-sm z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-xl shadow-xl border border-slate-200 w-full max-w-3xl max-h-[85vh] flex flex-col overflow-hidden animate-in fade-in zoom-in-95 duration-150">
              
              {/* Modal Header */}
              <div className="p-4 border-b border-slate-200 bg-slate-50 flex justify-between items-center">
                <div>
                  <h3 className="font-bold text-slate-900 text-sm flex items-center gap-2">
                    <FileText className="w-4 h-4 text-indigo-600" />
                    Moderate Document - {activeEditFile}
                  </h3>
                  <p className="text-[10px] text-slate-500 mt-0.5 font-sans">Edit raw content or weed out personal/non-client items.</p>
                </div>
                <button
                  onClick={() => setActiveEditFile(null)}
                  className="p-1 hover:bg-slate-255 rounded text-slate-400 hover:text-slate-600 transition-colors cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {/* Modal Tabs */}
              <div className="flex border-b border-slate-150 px-4 bg-slate-50/50">
                <button
                  onClick={() => setModalTab('editor')}
                  className={`px-4 py-2.5 text-xs font-bold border-b-2 font-sans transition-all cursor-pointer ${
                    modalTab === 'editor'
                      ? 'border-indigo-600 text-indigo-600 font-sans'
                      : 'border-transparent text-slate-600 hover:text-slate-900'
                  }`}
                >
                  File Editor
                </button>
                {activeEditFile.endsWith('.jsonl') && (
                  <button
                    onClick={() => setModalTab('moderator')}
                    className={`px-4 py-2.5 text-xs font-bold border-b-2 font-sans transition-all cursor-pointer ${
                      modalTab === 'moderator'
                        ? 'border-indigo-600 text-indigo-600 font-sans'
                        : 'border-transparent text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    Search & Weed (Moderator)
                  </button>
                )}
              </div>

              {/* Modal Body */}
              <div className="flex-1 overflow-y-auto p-5">
                {modalTab === 'editor' ? (
                  <div className="flex flex-col gap-3 h-full">
                    {/* Large file informational alert */}
                    {activeEditFileSize >= 500 * 1024 && (
                      <div className="p-4 bg-sky-50 border border-sky-200 text-sky-900 rounded-lg flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 text-xs font-sans">
                        <div className="flex gap-2.5">
                          <BookOpen className="w-5 h-5 text-sky-600 shrink-0 mt-0.5" />
                          <div>
                            <p className="font-bold text-sky-950">Large Dataset Preview ({formatSize(activeEditFileSize)})</p>
                            <p className="text-[10px] text-sky-700 mt-0.5">To prevent your browser from freezing, we show a read-only preview of the first 100 rows. You can moderate the file using the <strong>Search & Weed (Moderator)</strong> tab above, or download it to edit locally.</p>
                          </div>
                        </div>
                        <button
                          onClick={handleDownloadFullFile}
                          className="bg-sky-600 hover:bg-sky-700 text-white font-bold text-xs px-3.5 py-2 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent shrink-0 flex items-center gap-1.5 font-sans"
                        >
                          <UploadCloud className="w-3.5 h-3.5 rotate-180" />
                          Download File
                        </button>
                      </div>
                    )}

                    <div className="flex-1 flex flex-col gap-1.5">
                      <label className="text-[10px] font-bold text-slate-500 uppercase tracking-wider font-sans">
                        {activeEditFileSize >= 500 * 1024 ? 'First 100 rows (read-only)' : 'File content'}
                      </label>
                      {loadingFileContent ? (
                        <div className="py-20 text-center text-xs text-slate-400 font-sans">
                          Loading file content...
                        </div>
                      ) : (
                        <textarea
                          value={editorContent}
                          onChange={(e) => setEditorContent(e.target.value)}
                          readOnly={activeEditFileSize >= 500 * 1024}
                          rows={14}
                          className="w-full font-mono text-[11px] bg-slate-900 text-slate-100 p-3 rounded-lg border border-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500 h-96 resize-none"
                        />
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="flex flex-col gap-4 font-sans">
                    {/* Weeding controls info */}
                    <div className="p-3 bg-slate-50 border border-slate-200 text-slate-700 rounded-lg text-xs flex gap-2">
                      <BookOpen className="w-4 h-4 text-indigo-650 shrink-0" />
                      <div>
                        <p className="font-bold">Training Data Moderation</p>
                        <p className="text-[10px] text-slate-500 mt-0.5">Use this search utility to weed out personal conversations (e.g. chats mentioning family, friends, bank transfers, or unrelated topics) from the training examples.</p>
                      </div>
                    </div>

                    {/* Blacklist / Bulk actions */}
                    <div className="flex flex-wrap gap-2 items-center justify-between p-3 bg-indigo-50/50 border border-indigo-100 rounded-lg text-xs">
                      <div>
                        <p className="font-bold text-indigo-950">Bulk Pruning Utilities</p>
                        <p className="text-[10px] text-indigo-700">Quickly wipe accounts or generic private details.</p>
                      </div>
                      <button
                        onClick={handleBlacklistPurge}
                        className="bg-indigo-600 hover:bg-indigo-705 text-white text-xs font-bold px-3 py-1.5 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent font-sans"
                      >
                        Clean Common Blacklist
                      </button>
                    </div>

                    {/* Search row inputs */}
                    <div className="flex gap-2">
                      <div className="flex-1 relative">
                        <input
                          type="text"
                          value={modQuery}
                          onChange={(e) => setModQuery(e.target.value)}
                          onKeyDown={(e) => e.key === 'Enter' && handleSearchMod()}
                          placeholder="Search keywords, phone numbers, names..."
                          className="w-full text-xs border border-slate-350 rounded-lg pl-9 pr-3 py-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 font-sans"
                        />
                        <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
                      </div>
                      <button
                        onClick={handleSearchMod}
                        disabled={searchingMod || !modQuery.trim()}
                        className="bg-slate-905 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-bold px-4 py-2 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent font-sans"
                      >
                        {searchingMod ? 'Searching...' : 'Search'}
                      </button>
                    </div>

                    {/* Results table */}
                    <div className="flex flex-col gap-2">
                      {modResults.length > 0 && (
                        <div className="flex justify-between items-center text-xs">
                          <span className="font-bold text-slate-700">
                            Found {totalMatches} matches {totalMatches > 100 && '(showing first 100)'}
                          </span>
                          <button
                            onClick={() => handleBulkPurgeQuery(modQuery)}
                            className="text-xs font-bold text-rose-650 hover:text-rose-800 hover:underline flex items-center gap-1 cursor-pointer font-sans"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                            Delete All Matching Rows
                          </button>
                        </div>
                      )}

                      <div className="border border-slate-200 rounded-lg overflow-hidden max-h-[300px] overflow-y-auto bg-slate-50">
                        {modResults.length === 0 ? (
                          <div className="py-12 text-center text-xs text-slate-400 font-sans">
                            {searchingMod ? 'Retrieving search results...' : 'Enter a search term above to moderate rows.'}
                          </div>
                        ) : (
                          <table className="w-full text-xs font-sans border-collapse">
                            <thead>
                              <tr className="bg-slate-200 border-b border-slate-300 text-left font-bold text-slate-700">
                                <th className="p-2 w-10">Row</th>
                                <th className="p-2 w-1/2">Input</th>
                                <th className="p-2 w-1/2">Output</th>
                                <th className="p-2 text-center w-12">Action</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-200">
                              {modResults.map((item) => (
                                <tr key={item.index} className="hover:bg-slate-100 transition-colors">
                                  <td className="p-2 text-slate-500 font-semibold">{item.index + 1}</td>
                                  <td className="p-2 font-mono text-[10px] break-words text-slate-800">{item.input}</td>
                                  <td className="p-2 font-mono text-[10px] break-words text-indigo-900">{item.output}</td>
                                  <td className="p-2 text-center">
                                    <button
                                      onClick={() => handlePurgeIndex(item.index)}
                                      className="p-1 hover:bg-rose-100 rounded text-rose-600 transition-colors cursor-pointer"
                                      title="Purge row from file"
                                    >
                                      <Trash2 className="w-3.5 h-3.5" />
                                    </button>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Modal Footer */}
              <div className="p-4 border-t border-slate-200 bg-slate-50 flex justify-end gap-2">
                <button
                  onClick={() => setActiveEditFile(null)}
                  className="bg-white border border-slate-350 hover:bg-slate-50 text-slate-700 text-xs font-semibold px-4 py-2 rounded-lg shadow-sm transition-all cursor-pointer font-sans"
                >
                  Close
                </button>
                {modalTab === 'editor' && activeEditFileSize < 500 * 1024 && (
                  <button
                    onClick={handleSaveFileContent}
                    disabled={savingFileContent || loadingFileContent}
                    className="bg-indigo-600 hover:bg-indigo-705 disabled:opacity-50 text-white text-xs font-bold px-4 py-2 rounded-lg shadow-sm transition-all cursor-pointer border border-transparent font-sans"
                  >
                    {savingFileContent ? 'Saving Content...' : 'Save File Content'}
                  </button>
                )}
              </div>

            </div>
          </div>
        )}
      </div>
    </div>
  );
}


