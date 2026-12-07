import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  BellRing,
  Check,
  CheckCheck,
  Clock,
  ExternalLink,
  GitBranch,
  GitCommit,
  RefreshCw,
  Rocket,
  RotateCcw,
  ShieldAlert,
  Terminal,
  X,
} from 'lucide-react';
import {
  approveCodingTaskDeployment,
  CodingTask,
  CodingTaskLifecycleState,
  listCodingTasks,
  listOperationsNotifications,
  markAllOperationsNotificationsRead,
  markOperationsNotificationRead,
  OperationsNotification,
  proposeCodingTaskRelease,
  requeueCodingTask,
} from './api';

const POLL_INTERVAL_MS = 5000;

interface OperationsTaskCenterProps {
  variant?: 'light' | 'dark';
  onTasksChanged?: () => void;
}

const LIFECYCLE_LABELS: Record<CodingTaskLifecycleState, string> = {
  queued: 'Queued',
  claimed: 'Claimed',
  running: 'Running',
  test_failed: 'Tests Failed',
  review_ready: 'Review Ready',
  stale: 'Stale',
  deployment_awaiting_approval: 'Awaiting Release Approval',
  deploying: 'Deploying',
  deployed: 'Deployed',
  failed: 'Failed',
  cancelled: 'Cancelled',
  completed_no_changes: 'No Changes',
};

function lifecycleBadgeClass(state: CodingTaskLifecycleState, dark: boolean): string {
  switch (state) {
    case 'deployed':
      return dark
        ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
        : 'border-emerald-200 bg-emerald-50 text-emerald-700';
    case 'review_ready':
      return dark
        ? 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300'
        : 'border-cyan-200 bg-cyan-50 text-cyan-700';
    case 'deployment_awaiting_approval':
    case 'stale':
      return dark
        ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
        : 'border-amber-200 bg-amber-50 text-amber-800';
    case 'test_failed':
    case 'failed':
      return dark
        ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
        : 'border-rose-200 bg-rose-50 text-rose-700';
    case 'claimed':
    case 'running':
    case 'deploying':
      return dark
        ? 'border-indigo-500/40 bg-indigo-500/15 text-indigo-300'
        : 'border-indigo-200 bg-indigo-50 text-indigo-700';
    default:
      return dark
        ? 'border-slate-700 bg-slate-800 text-slate-300'
        : 'border-slate-200 bg-slate-100 text-slate-700';
  }
}

function formatVerification(verification: CodingTask['verification']): string | null {
  if (!verification) return null;
  if (typeof verification === 'string') return verification;
  if (typeof verification.summary === 'string' && verification.summary.trim()) {
    return verification.summary;
  }
  const parts: string[] = [];
  if (typeof verification.passed === 'boolean') {
    parts.push(verification.passed ? 'Passed' : 'Failed');
  }
  if (typeof verification.testsRun === 'number') {
    parts.push(`${verification.testsPassed ?? 0}/${verification.testsRun} passed`);
  }
  return parts.length > 0 ? parts.join(' · ') : null;
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

export default function OperationsTaskCenter({
  variant = 'light',
  onTasksChanged,
}: OperationsTaskCenterProps) {
  const dark = variant === 'dark';
  const [tasks, setTasks] = useState<CodingTask[]>([]);
  const [notifications, setNotifications] = useState<OperationsNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [busyTaskId, setBusyTaskId] = useState<string | null>(null);
  const [busyNotifications, setBusyNotifications] = useState(false);

  const [deployModalTask, setDeployModalTask] = useState<CodingTask | null>(null);
  const [deployConfirmationInput, setDeployConfirmationInput] = useState('');
  const [deploySubmitting, setDeploySubmitting] = useState(false);

  const seenNotificationIdsRef = useRef<Set<string>>(new Set());
  const initialLoadRef = useRef(true);
  const lastTaskSignatureRef = useRef<string | null>(null);
  const onTasksChangedRef = useRef(onTasksChanged);
  onTasksChangedRef.current = onTasksChanged;

  const fetchAll = useCallback(async (showSpinner = false) => {
    if (showSpinner) setLoading(true);
    try {
      const [taskList, notifPayload] = await Promise.all([
        listCodingTasks(),
        listOperationsNotifications(),
      ]);
      const nextSignature = taskList
        .map((task) => `${task.id}:${task.lifecycleState}:${task.deploymentActionId || ''}`)
        .join('|');
      if (lastTaskSignatureRef.current !== null && lastTaskSignatureRef.current !== nextSignature) {
        onTasksChangedRef.current?.();
      }
      lastTaskSignatureRef.current = nextSignature;
      setTasks(taskList);
      setNotifications(notifPayload.notifications);
      setUnreadCount(notifPayload.unreadCount);
      setError(null);

      if (initialLoadRef.current) {
        notifPayload.notifications.forEach((n) => seenNotificationIdsRef.current.add(n.id));
        initialLoadRef.current = false;
      } else {
        const newlyArrived = notifPayload.notifications.filter(
          (n) => !n.readAt && !seenNotificationIdsRef.current.has(n.id),
        );
        notifPayload.notifications.forEach((n) => seenNotificationIdsRef.current.add(n.id));
        if (
          newlyArrived.length > 0 &&
          typeof Notification !== 'undefined' &&
          Notification.permission === 'granted'
        ) {
          const latest = newlyArrived[0];
          try {
            new Notification(latest.title, { body: latest.message });
          } catch {
            // Ignore browser Notification construction restrictions in non-interactive contexts.
          }
        }
      }
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load coding tasks and notifications.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchAll(true);

    const pollIfVisible = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        void fetchAll(false);
      }
    };

    const intervalId = window.setInterval(pollIfVisible, POLL_INTERVAL_MS);
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        void fetchAll(false);
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [fetchAll]);

  const handleMarkRead = async (id: string) => {
    setBusyNotifications(true);
    setError(null);
    try {
      await markOperationsNotificationRead(id);
      await fetchAll(false);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not mark notification as read.');
    } finally {
      setBusyNotifications(false);
    }
  };

  const handleMarkAllRead = async () => {
    setBusyNotifications(true);
    setError(null);
    try {
      await markAllOperationsNotificationsRead();
      await fetchAll(false);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not mark all notifications as read.');
    } finally {
      setBusyNotifications(false);
    }
  };

  const handleRequeue = async (taskId: string) => {
    setBusyTaskId(taskId);
    setError(null);
    try {
      await requeueCodingTask(taskId);
      await fetchAll(false);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not requeue task.');
    } finally {
      setBusyTaskId(null);
    }
  };

  const handleProposeRelease = async (taskId: string) => {
    setBusyTaskId(taskId);
    setError(null);
    try {
      await proposeCodingTaskRelease(taskId);
      await fetchAll(false);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not propose production release.');
    } finally {
      setBusyTaskId(null);
    }
  };

  const openDeployModal = (task: CodingTask) => {
    setDeployModalTask(task);
    setDeployConfirmationInput('');
    setError(null);
  };

  const closeDeployModal = () => {
    if (deploySubmitting) return;
    setDeployModalTask(null);
    setDeployConfirmationInput('');
  };

  const requiredConfirmationPhrase = deployModalTask
    ? deployModalTask.deploymentConfirmationPhrase ||
      (deployModalTask.deploymentActionId ? `deploy ${deployModalTask.deploymentActionId}` : '')
    : '';

  const canConfirmDeploy =
    Boolean(deployModalTask) &&
    Boolean(requiredConfirmationPhrase) &&
    deployConfirmationInput.trim() === requiredConfirmationPhrase &&
    !deploySubmitting;

  const handleConfirmDeploy = async () => {
    if (!deployModalTask || !canConfirmDeploy) return;
    setDeploySubmitting(true);
    setError(null);
    try {
      await approveCodingTaskDeployment(deployModalTask.id, deployConfirmationInput.trim());
      setDeployModalTask(null);
      setDeployConfirmationInput('');
      await fetchAll(false);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not approve production deployment.');
    } finally {
      setDeploySubmitting(false);
    }
  };

  const containerClass = dark
    ? 'border-slate-800 bg-slate-900 text-slate-100'
    : 'border-slate-200 bg-slate-50 text-slate-900';

  const cardClass = dark
    ? 'border-slate-800 bg-slate-950/70 text-slate-200'
    : 'border-slate-200 bg-white text-slate-800';

  const mutedText = dark ? 'text-slate-400' : 'text-slate-500';

  return (
    <div
      className={`border-b px-4 py-3 ${containerClass}`}
      data-testid="operations-task-center"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Terminal className={`h-3.5 w-3.5 ${dark ? 'text-indigo-300' : 'text-indigo-600'}`} />
          <span className="text-[11px] font-black uppercase tracking-wider">
            Coding Tasks &amp; Release Board
          </span>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
              dark ? 'bg-slate-800 text-slate-300' : 'bg-slate-200 text-slate-700'
            }`}
          >
            {tasks.length}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setNotificationsOpen((prev) => !prev)}
            data-testid="operations-notifications-toggle"
            className={`relative inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[10px] font-bold transition ${
              dark
                ? 'border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700'
                : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-100'
            }`}
          >
            {unreadCount > 0 ? (
              <BellRing className="h-3.5 w-3.5 text-amber-500" />
            ) : (
              <Bell className="h-3.5 w-3.5" />
            )}
            <span>Notifications</span>
            {unreadCount > 0 && (
              <span
                data-testid="operations-notifications-badge"
                className="rounded-full bg-rose-600 px-1.5 py-0.5 text-[9px] font-black text-white"
              >
                {unreadCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => void fetchAll(true)}
            disabled={loading}
            aria-label="Refresh coding tasks and notifications"
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-bold transition disabled:opacity-50 ${
              dark
                ? 'border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700'
                : 'border-slate-300 bg-white text-slate-600 hover:bg-slate-100'
            }`}
          >
            <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div
          className={`mt-2 flex items-center gap-2 rounded-lg border px-3 py-2 text-[10px] font-semibold ${
            dark
              ? 'border-rose-500/40 bg-rose-500/10 text-rose-200'
              : 'border-rose-200 bg-rose-50 text-rose-800'
          }`}
          role="alert"
        >
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {(notificationsOpen || unreadCount > 0) && (
        <div
          data-testid="operations-notification-centre"
          className={`mt-3 rounded-xl border p-3 ${cardClass}`}
        >
          <div className="mb-2 flex items-center justify-between gap-2">
            <span className="text-[10px] font-black uppercase tracking-wider">
              Durable Notification Centre ({unreadCount} unread)
            </span>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={() => void handleMarkAllRead()}
                disabled={busyNotifications}
                data-testid="operations-notifications-read-all"
                className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-bold transition disabled:opacity-50 ${
                  dark
                    ? 'bg-indigo-500/20 text-indigo-200 hover:bg-indigo-500/30'
                    : 'bg-indigo-50 text-indigo-700 hover:bg-indigo-100'
                }`}
              >
                <CheckCheck className="h-3 w-3" /> Mark all read
              </button>
            )}
          </div>

          {notifications.length === 0 ? (
            <p className={`text-[10px] ${mutedText}`}>No durable notifications yet.</p>
          ) : (
            <div className="max-h-44 space-y-1.5 overflow-y-auto">
              {notifications.slice(0, 10).map((notif) => (
                <div
                  key={notif.id}
                  className={`flex items-start justify-between gap-2 rounded-lg border px-2.5 py-2 text-[10px] ${
                    notif.readAt
                      ? dark
                        ? 'border-slate-800 bg-slate-900/50 opacity-70'
                        : 'border-slate-100 bg-slate-50 opacity-75'
                      : dark
                        ? 'border-indigo-500/40 bg-indigo-500/10'
                        : 'border-indigo-200 bg-indigo-50/60'
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-bold">{notif.title}</span>
                      <span className={`text-[9px] ${mutedText}`}>
                        {formatTimestamp(notif.createdAt)}
                      </span>
                    </div>
                    <p className={`mt-0.5 leading-snug ${dark ? 'text-slate-300' : 'text-slate-600'}`}>
                      {notif.message}
                    </p>
                  </div>
                  {!notif.readAt && (
                    <button
                      type="button"
                      onClick={() => void handleMarkRead(notif.id)}
                      disabled={busyNotifications}
                      data-testid={`operations-notification-read-${notif.id}`}
                      className={`inline-flex shrink-0 items-center gap-1 rounded px-2 py-1 text-[9px] font-bold transition disabled:opacity-50 ${
                        dark
                          ? 'bg-slate-800 text-slate-200 hover:bg-slate-700'
                          : 'bg-white text-slate-700 ring-1 ring-slate-200 hover:bg-slate-100'
                      }`}
                    >
                      <Check className="h-2.5 w-2.5" /> Mark read
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {tasks.length > 0 && (
        <div className="mt-3 max-h-72 space-y-2 overflow-y-auto">
          {tasks.map((task) => {
            const verificationText = formatVerification(task.verification);
            const isBusy = busyTaskId === task.id;
            return (
              <div
                key={task.id}
                data-testid={`coding-task-card-${task.id}`}
                className={`rounded-xl border p-3 ${cardClass}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-bold">{task.title}</span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[9px] font-black uppercase tracking-wider ${lifecycleBadgeClass(
                          task.lifecycleState,
                          dark,
                        )}`}
                      >
                        {LIFECYCLE_LABELS[task.lifecycleState] ?? task.lifecycleState}
                      </span>
                      {task.preApprovedForImplementation && (
                        <span
                          className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${
                            dark ? 'bg-indigo-500/20 text-indigo-200' : 'bg-indigo-50 text-indigo-700'
                          }`}
                        >
                          Pre-approved branch
                        </span>
                      )}
                      {task.turboMode && (
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[9px] font-bold ${
                            dark
                              ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                              : 'border-amber-300 bg-amber-50 text-amber-800'
                          }`}
                        >
                          Turbo
                        </span>
                      )}
                    </div>

                    <div className={`mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] ${mutedText}`}>
                      <span>Created by {task.createdBy || 'system'} · {formatTimestamp(task.createdAt)}</span>
                      {task.workerClaimedAt && (
                        <span className="inline-flex items-center gap-1">
                          <Clock className="h-3 w-3" /> Claimed {formatTimestamp(task.workerClaimedAt)}
                        </span>
                      )}
                      {task.branch && (
                        <span className="inline-flex items-center gap-1 font-mono">
                          <GitBranch className="h-3 w-3" /> {task.branch}
                        </span>
                      )}
                      {task.commitSha && (
                        <span className="inline-flex items-center gap-1 font-mono">
                          <GitCommit className="h-3 w-3" /> {task.commitSha.slice(0, 7)}
                        </span>
                      )}
                      {task.workerRunUrl && (
                        <a
                          href={task.workerRunUrl}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 font-semibold text-indigo-500 underline"
                        >
                          Run <ExternalLink className="h-2.5 w-2.5" />
                        </a>
                      )}
                    </div>

                    {verificationText && (
                      <p className={`mt-1 text-[10px] ${dark ? 'text-slate-300' : 'text-slate-700'}`}>
                        Verification: {verificationText}
                      </p>
                    )}

                    {(task.finalDeploymentStatus || task.healthUrl) && (
                      <p className={`mt-1 text-[10px] ${dark ? 'text-emerald-300' : 'text-emerald-700'}`}>
                        Deployment: {task.finalDeploymentStatus || 'active'}
                        {task.healthUrl && (
                          <>
                            {' · '}
                            <a href={task.healthUrl} target="_blank" rel="noreferrer" className="underline">
                              Health check
                            </a>
                          </>
                        )}
                      </p>
                    )}

                    {task.error && (
                      <p className={`mt-1 text-[10px] font-semibold ${dark ? 'text-rose-300' : 'text-rose-700'}`}>
                        Error: {task.error}
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                    {(task.lifecycleState === 'stale' ||
                      task.lifecycleState === 'test_failed' ||
                      task.lifecycleState === 'failed') && (
                      <button
                        type="button"
                        onClick={() => void handleRequeue(task.id)}
                        disabled={isBusy}
                        data-testid="coding-task-requeue-btn"
                        className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-[10px] font-bold text-white transition hover:bg-amber-700 disabled:opacity-50"
                      >
                        <RotateCcw className="h-3 w-3" /> Requeue from Main
                      </button>
                    )}

                    {task.lifecycleState === 'review_ready' && (
                      <button
                        type="button"
                        onClick={() => void handleProposeRelease(task.id)}
                        disabled={isBusy}
                        data-testid="coding-task-propose-release-btn"
                        className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-[10px] font-bold text-white transition hover:bg-indigo-700 disabled:opacity-50"
                      >
                        <Rocket className="h-3 w-3" /> Propose Production Release
                      </button>
                    )}

                    {task.lifecycleState === 'deployment_awaiting_approval' && (
                      <button
                        type="button"
                        onClick={() => openDeployModal(task)}
                        disabled={isBusy}
                        data-testid="coding-task-approve-release-btn"
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[10px] font-bold text-white transition hover:bg-emerald-700 disabled:opacity-50"
                      >
                        <Rocket className="h-3 w-3" /> Approve Production Release
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {deployModalTask && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="deploy-modal-title"
          data-testid="coding-task-deploy-modal"
        >
          <div
            className={`w-full max-w-md rounded-2xl border p-5 shadow-2xl ${
              dark ? 'border-slate-700 bg-slate-900 text-slate-100' : 'border-slate-200 bg-white text-slate-900'
            }`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-5 w-5 text-emerald-500" />
                <h3 id="deploy-modal-title" className="text-sm font-black">
                  Confirm Production Release
                </h3>
              </div>
              <button
                type="button"
                onClick={closeDeployModal}
                disabled={deploySubmitting}
                aria-label="Close release confirmation modal"
                className={`rounded-lg p-1 ${dark ? 'text-slate-400 hover:bg-slate-800' : 'text-slate-500 hover:bg-slate-100'}`}
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className={`mt-2 text-xs leading-relaxed ${dark ? 'text-slate-300' : 'text-slate-600'}`}>
              You are about to promote and deploy <strong>{deployModalTask.title}</strong> to production.
              To confirm, type the exact confirmation phrase below:
            </p>

            <div
              className={`mt-3 rounded-lg border px-3 py-2 font-mono text-xs font-bold ${
                dark
                  ? 'border-slate-700 bg-slate-950 text-emerald-300'
                  : 'border-slate-200 bg-slate-50 text-emerald-700'
              }`}
            >
              {requiredConfirmationPhrase || 'Missing deployment action ID'}
            </div>

            <input
              type="text"
              value={deployConfirmationInput}
              onChange={(event) => setDeployConfirmationInput(event.target.value)}
              placeholder={requiredConfirmationPhrase}
              disabled={deploySubmitting}
              data-testid="coding-task-deploy-input"
              className={`mt-3 w-full rounded-xl border px-3 py-2 text-xs font-mono outline-none focus:border-emerald-500 ${
                dark
                  ? 'border-slate-700 bg-slate-950 text-white placeholder:text-slate-600'
                  : 'border-slate-300 bg-white text-slate-900 placeholder:text-slate-400'
              }`}
            />

            <div className="mt-4 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={closeDeployModal}
                disabled={deploySubmitting}
                className={`rounded-xl border px-3 py-2 text-xs font-bold transition ${
                  dark
                    ? 'border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700'
                    : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-100'
                }`}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmDeploy()}
                disabled={!canConfirmDeploy}
                data-testid="coding-task-deploy-confirm"
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-black text-white transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {deploySubmitting ? (
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Rocket className="h-3.5 w-3.5" />
                )}
                Confirm Release
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
