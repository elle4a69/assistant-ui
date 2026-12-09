package au.assistantui.employee

data class PendingAckEntry(
    val alertId: String,
    val ackEndpoint: String,
    val enqueuedAtMs: Long,
    val attemptCount: Int = 0
)

interface PendingAckPersistence {
    fun loadPendingAcks(): List<PendingAckEntry>
    fun savePendingAcks(entries: List<PendingAckEntry>): Boolean
    fun clearPendingAcks(): Boolean
}

/**
 * Crash-safe pending-ack tracker for declarative alert acknowledgments.
 *
 * Ensures that tapping "OK" on an alert (e.g. `booking_end_warning`) persists the
 * pending ack across transient network/server failures and retries with bounded
 * backoff until a terminal HTTP response (`2xx`, `404`, `410`) or expiry.
 */
class PendingAckTracker(
    private val persistence: PendingAckPersistence,
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    private val maxAttempts: Int = DEFAULT_MAX_ATTEMPTS,
    private val maxAgeMs: Long = DEFAULT_MAX_AGE_MS
) {
    private val lock = Any()

    fun enqueue(alertId: String, ackEndpoint: String): PendingAckEntry? = synchronized(lock) {
        if (alertId.isBlank() || ackEndpoint.isBlank() || !ackEndpoint.startsWith("/")) {
            return null
        }

        val now = nowMs()
        val active = loadActiveLocked(now).filterNot { it.alertId == alertId }
        val entry = PendingAckEntry(
            alertId = alertId,
            ackEndpoint = ackEndpoint,
            enqueuedAtMs = now,
            attemptCount = 0
        )
        persistence.savePendingAcks(active + entry)
        return entry
    }

    fun isPending(alertId: String): Boolean = synchronized(lock) {
        if (alertId.isBlank()) return false
        val active = loadActiveLocked(nowMs())
        return active.any { it.alertId == alertId }
    }

    fun shouldSuppressAlert(alertId: String, isSilenceBehavior: Boolean): Boolean {
        if (isSilenceBehavior || alertId.isBlank()) {
            return false
        }
        return isPending(alertId)
    }

    fun getDuePendingAcks(): List<PendingAckEntry> = synchronized(lock) {
        return loadActiveLocked(nowMs())
    }

    fun remove(alertId: String): Boolean = synchronized(lock) {
        if (alertId.isBlank()) return false
        val existing = persistence.loadPendingAcks()
        val remaining = existing.filterNot { it.alertId == alertId }
        if (remaining.size == existing.size) {
            return false
        }
        persistence.savePendingAcks(remaining)
        return true
    }

    /**
     * Records a non-terminal delivery failure for [alertId] and returns the next retry delay in ms,
     * or `null` if the entry was not found or has exceeded [maxAttempts] / [maxAgeMs] and was dropped.
     */
    fun recordFailureAndGetRetryDelayMs(alertId: String): Long? = synchronized(lock) {
        if (alertId.isBlank()) return null
        val now = nowMs()
        val existing = persistence.loadPendingAcks()
        val target = existing.firstOrNull { it.alertId == alertId } ?: return null

        val nextAttempt = target.attemptCount + 1
        if (nextAttempt >= maxAttempts || isAgeExpired(target.enqueuedAtMs, now)) {
            val remaining = existing.filterNot { it.alertId == alertId || isExpired(it, now) }
            persistence.savePendingAcks(remaining)
            return null
        }

        val updatedTarget = target.copy(attemptCount = nextAttempt)
        val updatedList = existing
            .filterNot { isExpired(it, now) }
            .map { if (it.alertId == alertId) updatedTarget else it }
        persistence.savePendingAcks(updatedList)

        val backoffIndex = (nextAttempt - 1).coerceIn(0, RETRY_BACKOFF_MS.lastIndex)
        return RETRY_BACKOFF_MS[backoffIndex]
    }

    fun clearAll(): Boolean = synchronized(lock) {
        persistence.clearPendingAcks()
    }

    private fun loadActiveLocked(now: Long): List<PendingAckEntry> {
        val loaded = persistence.loadPendingAcks()
        if (loaded.isEmpty()) return emptyList()
        val active = loaded.filterNot { isExpired(it, now) }
        if (active.size != loaded.size) {
            persistence.savePendingAcks(active)
        }
        return active
    }

    private fun isExpired(entry: PendingAckEntry, now: Long): Boolean {
        return entry.attemptCount >= maxAttempts || isAgeExpired(entry.enqueuedAtMs, now)
    }

    private fun isAgeExpired(enqueuedAtMs: Long, now: Long): Boolean {
        return (now - enqueuedAtMs) >= maxAgeMs
    }

    companion object {
        const val DEFAULT_MAX_ATTEMPTS = 20
        const val DEFAULT_MAX_AGE_MS = 30L * 60L * 1000L
        val RETRY_BACKOFF_MS = longArrayOf(2_000L, 5_000L, 15_000L, 30_000L)

        fun isTerminalHttpStatus(statusCode: Int): Boolean {
            return statusCode in 200..299 || statusCode == 404 || statusCode == 410
        }
    }
}
