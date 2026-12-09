package au.assistantui.employee

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PendingAckTrackerTest {

    private class InMemoryPendingAckPersistence : PendingAckPersistence {
        var entries: List<PendingAckEntry> = emptyList()
        var clearCalls: Int = 0

        override fun loadPendingAcks(): List<PendingAckEntry> = entries

        override fun savePendingAcks(entries: List<PendingAckEntry>): Boolean {
            this.entries = entries.toList()
            return true
        }

        override fun clearPendingAcks(): Boolean {
            entries = emptyList()
            clearCalls++
            return true
        }
    }

    @Test
    fun enqueueAndRemoveOnTerminalHttpStatuses2xx404And410() {
        val persistence = InMemoryPendingAckPersistence()
        var now = 1_000L
        val tracker = PendingAckTracker(persistence = persistence, nowMs = { now })

        val entry = tracker.enqueue(
            alertId = "booking_end_warning:123",
            ackEndpoint = "/api/employee/alerts/booking_end_warning:123/ack"
        )
        assertNotNull(entry)
        assertEquals(0, entry!!.attemptCount)
        assertTrue(tracker.isPending("booking_end_warning:123"))
        assertEquals(1, tracker.getDuePendingAcks().size)

        // Terminal HTTP statuses: 2xx, 404, 410
        assertTrue(PendingAckTracker.isTerminalHttpStatus(200))
        assertTrue(PendingAckTracker.isTerminalHttpStatus(204))
        assertTrue(PendingAckTracker.isTerminalHttpStatus(404))
        assertTrue(PendingAckTracker.isTerminalHttpStatus(410))

        // Non-terminal statuses
        assertFalse(PendingAckTracker.isTerminalHttpStatus(408))
        assertFalse(PendingAckTracker.isTerminalHttpStatus(429))
        assertFalse(PendingAckTracker.isTerminalHttpStatus(500))
        assertFalse(PendingAckTracker.isTerminalHttpStatus(503))

        assertTrue(tracker.remove("booking_end_warning:123"))
        assertFalse(tracker.isPending("booking_end_warning:123"))
        assertTrue(tracker.getDuePendingAcks().isEmpty())
        assertFalse(tracker.remove("booking_end_warning:123"))
    }

    @Test
    fun keepsPendingAckOnFailureWithBoundedBackoffAndDropsAfterMaxAttempts() {
        val persistence = InMemoryPendingAckPersistence()
        var now = 10_000L
        val tracker = PendingAckTracker(
            persistence = persistence,
            nowMs = { now },
            maxAttempts = 6,
            maxAgeMs = 30L * 60L * 1000L
        )

        tracker.enqueue("alert-retry", "/api/employee/alerts/alert-retry/ack")

        // Attempts 1..5 return bounded backoff: 2s, 5s, 15s, 30s, 30s
        assertEquals(2_000L, tracker.recordFailureAndGetRetryDelayMs("alert-retry"))
        assertEquals(1, persistence.entries.single().attemptCount)
        assertTrue(tracker.isPending("alert-retry"))

        assertEquals(5_000L, tracker.recordFailureAndGetRetryDelayMs("alert-retry"))
        assertEquals(15_000L, tracker.recordFailureAndGetRetryDelayMs("alert-retry"))
        assertEquals(30_000L, tracker.recordFailureAndGetRetryDelayMs("alert-retry"))
        assertEquals(30_000L, tracker.recordFailureAndGetRetryDelayMs("alert-retry"))
        assertEquals(5, persistence.entries.single().attemptCount)
        assertTrue(tracker.isPending("alert-retry"))

        // 6th failure reaches maxAttempts (6) -> dropped
        assertNull(tracker.recordFailureAndGetRetryDelayMs("alert-retry"))
        assertFalse(tracker.isPending("alert-retry"))
        assertTrue(tracker.getDuePendingAcks().isEmpty())
    }

    @Test
    fun dropsPendingAckAfterMaxAgeExpiry() {
        val persistence = InMemoryPendingAckPersistence()
        var now = 100_000L
        val maxAgeMs = 30L * 60L * 1000L
        val tracker = PendingAckTracker(
            persistence = persistence,
            nowMs = { now },
            maxAttempts = 20,
            maxAgeMs = maxAgeMs
        )

        tracker.enqueue("alert-age", "/api/employee/alerts/alert-age/ack")
        assertTrue(tracker.isPending("alert-age"))

        // Advance 29m59s: still valid
        now += maxAgeMs - 1_000L
        assertTrue(tracker.isPending("alert-age"))
        assertEquals(1, tracker.getDuePendingAcks().size)

        // Advance past 30m: expired and pruned
        now += 1_000L
        assertFalse(tracker.isPending("alert-age"))
        assertTrue(tracker.getDuePendingAcks().isEmpty())
        assertNull(tracker.recordFailureAndGetRetryDelayMs("alert-age"))
    }

    @Test
    fun suppressesLocalReAlertWhileAckIsPendingExceptSilence() {
        val persistence = InMemoryPendingAckPersistence()
        val tracker = PendingAckTracker(persistence = persistence, nowMs = { 5_000L })

        tracker.enqueue("booking_end_warning:99", "/api/employee/alerts/booking_end_warning:99/ack")

        assertTrue(tracker.shouldSuppressAlert("booking_end_warning:99", isSilenceBehavior = false))
        assertFalse(tracker.shouldSuppressAlert("booking_end_warning:99", isSilenceBehavior = true))
        assertFalse(tracker.shouldSuppressAlert("other-alert", isSilenceBehavior = false))

        tracker.remove("booking_end_warning:99")
        assertFalse(tracker.shouldSuppressAlert("booking_end_warning:99", isSilenceBehavior = false))
    }

    @Test
    fun clearAllClearsPersistedPendingAcks() {
        val persistence = InMemoryPendingAckPersistence()
        val tracker = PendingAckTracker(persistence = persistence, nowMs = { 5_000L })

        tracker.enqueue("alert-1", "/api/employee/alerts/alert-1/ack")
        tracker.enqueue("alert-2", "/api/employee/alerts/alert-2/ack")
        assertEquals(2, tracker.getDuePendingAcks().size)

        assertTrue(tracker.clearAll())
        assertEquals(1, persistence.clearCalls)
        assertTrue(persistence.entries.isEmpty())
        assertFalse(tracker.isPending("alert-1"))
        assertFalse(tracker.isPending("alert-2"))
    }
}
