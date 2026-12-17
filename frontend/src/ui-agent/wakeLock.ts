import { getUserNativeBridge } from '../useArrivalVoiceCall';
import { recordRachelDiagEvent } from './diagnostics';

export function isScreenWakeLockSupported(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    'wakeLock' in navigator &&
    typeof navigator.wakeLock?.request === 'function'
  );
}

export interface ScreenWakeLockController {
  acquire: (reason?: string) => void;
  release: () => void;
  isWanted: () => boolean;
}

export function createScreenWakeLockController(): ScreenWakeLockController {
  let wanted = false;
  let sentinel: WakeLockSentinel | null = null;
  let requesting = false;
  let visibilityListenerAttached = false;
  let nativeKeepOnActive = false;

  const setNativeKeepScreenOn = (enabled: boolean) => {
    if (nativeKeepOnActive === enabled) return;
    nativeKeepOnActive = enabled;
    try {
      getUserNativeBridge()?.setKeepScreenOn?.(enabled);
    } catch (err) {
      const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
      recordRachelDiagEvent('wake_lock_error', `native setKeepScreenOn(${enabled}): ${msg}`);
    }
  };

  const handleSentinelRelease = () => {
    sentinel = null;
    recordRachelDiagEvent(
      'wake_lock_released',
      wanted ? 'system_released' : 'manual_release',
    );
  };

  const requestSentinel = async (reason: string): Promise<void> => {
    if (!wanted || requesting || sentinel !== null || !isScreenWakeLockSupported()) {
      return;
    }
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
      return;
    }

    requesting = true;
    try {
      const acquired = await navigator.wakeLock.request('screen');
      if (!wanted) {
        try {
          await acquired.release();
        } catch {
          // Ignore release errors when wake lock is no longer wanted
        }
        return;
      }
      sentinel = acquired;
      acquired.addEventListener('release', handleSentinelRelease, { once: true });
      recordRachelDiagEvent('wake_lock_acquired', reason);
    } catch (err) {
      const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
      recordRachelDiagEvent('wake_lock_error', `${reason}: ${msg}`);
    } finally {
      requesting = false;
    }
  };

  const handleVisibilityChange = () => {
    if (
      wanted &&
      typeof document !== 'undefined' &&
      document.visibilityState === 'visible' &&
      sentinel === null
    ) {
      void requestSentinel('visibility_reacquire');
    }
  };

  const attachVisibilityListener = () => {
    if (visibilityListenerAttached || typeof document === 'undefined') return;
    document.addEventListener('visibilitychange', handleVisibilityChange);
    visibilityListenerAttached = true;
  };

  const detachVisibilityListener = () => {
    if (!visibilityListenerAttached || typeof document === 'undefined') return;
    document.removeEventListener('visibilitychange', handleVisibilityChange);
    visibilityListenerAttached = false;
  };

  const acquire = (reason = 'rachel_active') => {
    wanted = true;
    attachVisibilityListener();
    setNativeKeepScreenOn(true);
    void requestSentinel(reason);
  };

  const release = () => {
    wanted = false;
    detachVisibilityListener();
    setNativeKeepScreenOn(false);

    const activeSentinel = sentinel;
    sentinel = null;
    if (activeSentinel) {
      try {
        activeSentinel.removeEventListener('release', handleSentinelRelease);
      } catch {
        // Ignore listener removal errors
      }
      void activeSentinel
        .release()
        .then(() => {
          recordRachelDiagEvent('wake_lock_released', 'manual_release');
        })
        .catch((err) => {
          const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
          recordRachelDiagEvent('wake_lock_error', `release: ${msg}`);
        });
    }
  };

  const isWanted = () => wanted;

  return { acquire, release, isWanted };
}
