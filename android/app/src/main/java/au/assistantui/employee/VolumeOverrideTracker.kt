package au.assistantui.employee

interface VolumePersistence {
    fun getPreOverrideAlarmVolume(): Int
    fun commitPreOverrideAlarmVolume(volume: Int): Boolean
}

interface AlarmStreamController {
    fun getCurrentAlarmVolume(): Int
    fun getMaxAlarmVolume(): Int

    @Throws(SecurityException::class)
    fun setAlarmVolume(volume: Int)
}

sealed class VolumeEngageResult {
    data class Overridden(val savedVolume: Int, val appliedMaxVolume: Int) : VolumeEngageResult()
    data class BlockedByDndPolicy(val message: String) : VolumeEngageResult()
    data object Unavailable : VolumeEngageResult()
}

/**
 * Crash-safe STREAM_ALARM volume override state machine.
 *
 * Invariants:
 * 1. `preOverrideAlarmVolume` uses `-1` as the "no active override" sentinel.
 * 2. When an alarm starts with `forceMaxAlarmVolume = true`, the user's original
 *    volume is synchronously committed (`commit()`) ONLY when `preOverrideAlarmVolume == -1`,
 *    preventing back-to-back or overlapping alarms from clobbering the original level with 100%.
 * 3. On alarm completion, user acknowledgment, WebRTC voice call handoff, OR startup
 *    crash recovery (`MainActivity.onCreate` / `EmployeeEventForegroundService.onCreate`),
 *    the saved volume is restored and the sentinel is reset to `-1`.
 */
class VolumeOverrideTracker(
    private val persistence: VolumePersistence,
    private val streamController: AlarmStreamController
) {
    private val lock = Any()

    fun engageMaxVolume(): VolumeEngageResult = synchronized(lock) {
        val maxVol = streamController.getMaxAlarmVolume()
        if (maxVol <= 0) {
            return VolumeEngageResult.Unavailable
        }

        val currentVol = streamController.getCurrentAlarmVolume().coerceIn(0, maxVol)
        val existingSaved = persistence.getPreOverrideAlarmVolume()
        val freshlySaved = existingSaved == NO_OVERRIDE_SENTINEL

        if (freshlySaved) {
            persistence.commitPreOverrideAlarmVolume(currentVol)
        }

        val effectiveSaved = if (freshlySaved) currentVol else existingSaved
        return try {
            streamController.setAlarmVolume(maxVol)
            VolumeEngageResult.Overridden(savedVolume = effectiveSaved, appliedMaxVolume = maxVol)
        } catch (secEx: SecurityException) {
            if (freshlySaved) {
                persistence.commitPreOverrideAlarmVolume(NO_OVERRIDE_SENTINEL)
            }
            VolumeEngageResult.BlockedByDndPolicy(
                secEx.message ?: "Notification policy access is required to override Do Not Disturb."
            )
        }
    }

    fun restoreVolumeIfOverridden(): Boolean = synchronized(lock) {
        val saved = persistence.getPreOverrideAlarmVolume()
        if (saved == NO_OVERRIDE_SENTINEL) {
            return false
        }

        val maxVol = streamController.getMaxAlarmVolume().coerceAtLeast(0)
        val targetVol = saved.coerceIn(0, maxVol)
        return try {
            if (maxVol > 0) {
                streamController.setAlarmVolume(targetVol)
            }
            persistence.commitPreOverrideAlarmVolume(NO_OVERRIDE_SENTINEL)
            true
        } catch (_: SecurityException) {
            // Keep the saved volume persisted so once DND is lifted or policy granted,
            // next recovery cycle can still restore the user's pre-alarm volume.
            false
        }
    }

    fun recoverStaleOverrideIfIdle(isAlarmCurrentlyPlaying: Boolean): Boolean = synchronized(lock) {
        if (isAlarmCurrentlyPlaying) {
            return false
        }
        return restoreVolumeIfOverridden()
    }

    companion object {
        const val NO_OVERRIDE_SENTINEL = -1
    }
}
