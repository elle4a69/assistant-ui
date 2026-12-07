package au.assistantui.employee

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VolumeOverrideTrackerTest {

    private class InMemoryVolumePersistence(
        initialSaved: Int = VolumeOverrideTracker.NO_OVERRIDE_SENTINEL
    ) : VolumePersistence {
        var persistedValue: Int = initialSaved
        var commitCalls: Int = 0

        override fun getPreOverrideAlarmVolume(): Int = persistedValue

        override fun commitPreOverrideAlarmVolume(volume: Int): Boolean {
            persistedValue = volume
            commitCalls++
            return true
        }
    }

    private class RecordingStreamController(
        var currentVolume: Int = 3,
        val maxVolume: Int = 15,
        var throwSecurityException: Boolean = false
    ) : AlarmStreamController {
        override fun getCurrentAlarmVolume(): Int = currentVolume
        override fun getMaxAlarmVolume(): Int = maxVolume
        override fun setAlarmVolume(volume: Int) {
            if (throwSecurityException) {
                throw SecurityException("Not allowed to change Do Not Disturb state")
            }
            currentVolume = volume
        }
    }

    @Test
    fun preservesOriginalVolumeAcrossOverlappingAlarmsAndRestoresCleanly() {
        val store = InMemoryVolumePersistence()
        val stream = RecordingStreamController(currentVolume = 4, maxVolume = 15)
        val tracker = VolumeOverrideTracker(store, stream)

        // First alarm engages override from 4 -> 15
        val first = tracker.engageMaxVolume()
        assertTrue(first is VolumeEngageResult.Overridden)
        assertEquals(4, store.persistedValue)
        assertEquals(15, stream.currentVolume)

        // Second overlapping alarm arrives while volume is already at 15:
        // must NOT overwrite persisted 4 with 15!
        val second = tracker.engageMaxVolume()
        assertTrue(second is VolumeEngageResult.Overridden)
        assertEquals(4, store.persistedValue)
        assertEquals(15, stream.currentVolume)

        // Restoring returns stream to 4 and resets sentinel to -1
        assertTrue(tracker.restoreVolumeIfOverridden())
        assertEquals(4, stream.currentVolume)
        assertEquals(VolumeOverrideTracker.NO_OVERRIDE_SENTINEL, store.persistedValue)
        assertFalse(tracker.restoreVolumeIfOverridden())
    }

    @Test
    fun recoversPreOverrideVolumeOnStartupAfterMidAlarmProcessKill() {
        // Simulate process killed while alarm had overridden volume from 2 -> 15
        val store = InMemoryVolumePersistence(initialSaved = 2)
        val stream = RecordingStreamController(currentVolume = 15, maxVolume = 15)
        val restartedTracker = VolumeOverrideTracker(store, stream)

        assertFalse(restartedTracker.recoverStaleOverrideIfIdle(isAlarmCurrentlyPlaying = true))
        assertEquals(15, stream.currentVolume)

        assertTrue(restartedTracker.recoverStaleOverrideIfIdle(isAlarmCurrentlyPlaying = false))
        assertEquals(2, stream.currentVolume)
        assertEquals(VolumeOverrideTracker.NO_OVERRIDE_SENTINEL, store.persistedValue)
    }

    @Test
    fun rollsBackSentinelWhenDndPolicyBlocksVolumeRaise() {
        val store = InMemoryVolumePersistence()
        val stream = RecordingStreamController(
            currentVolume = 0,
            maxVolume = 15,
            throwSecurityException = true
        )
        val tracker = VolumeOverrideTracker(store, stream)

        val result = tracker.engageMaxVolume()
        assertTrue(result is VolumeEngageResult.BlockedByDndPolicy)
        assertEquals(0, stream.currentVolume)
        assertEquals(VolumeOverrideTracker.NO_OVERRIDE_SENTINEL, store.persistedValue)
    }
}
