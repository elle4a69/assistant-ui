package au.assistantui.employee

sealed class SseDispatch {
    data class Message(
        val id: Long?,
        val rawId: String?,
        val event: String,
        val data: String
    ) : SseDispatch()

    data class KeepAliveComment(val comment: String) : SseDispatch()
    data class RetryHint(val retryMillis: Long) : SseDispatch()
}

/**
 * Stateful line-by-line W3C Server-Sent Events parser.
 */
class SseParser(initialLastEventId: Long = -1L) {

    var lastEventId: Long = initialLastEventId
        private set

    private var pendingRawId: String? = null
    private var pendingEventName: String = ""
    private val pendingDataLines = mutableListOf<String>()

    fun feedLine(rawLine: String): SseDispatch? {
        val line = rawLine.removeSuffix("\r")

        if (line.isEmpty()) {
            if (pendingDataLines.isEmpty()) {
                pendingEventName = ""
                pendingRawId = null
                return null
            }
            val dataPayload = pendingDataLines.joinToString("\n")
            val eventType = pendingEventName.ifBlank { "message" }
            val parsedId = pendingRawId?.trim()?.toLongOrNull()
            if (parsedId != null && parsedId >= 0L) {
                lastEventId = parsedId
            }
            val emittedRawId = pendingRawId
            pendingDataLines.clear()
            pendingEventName = ""
            pendingRawId = null
            return SseDispatch.Message(
                id = parsedId ?: lastEventId.takeIf { it >= 0L },
                rawId = emittedRawId,
                event = eventType,
                data = dataPayload
            )
        }

        if (line.startsWith(":")) {
            return SseDispatch.KeepAliveComment(line.substring(1).trimStart())
        }

        val colonIndex = line.indexOf(':')
        val field: String
        val rawValue: String
        if (colonIndex == -1) {
            field = line
            rawValue = ""
        } else {
            field = line.substring(0, colonIndex)
            val afterColon = line.substring(colonIndex + 1)
            rawValue = if (afterColon.startsWith(" ")) afterColon.substring(1) else afterColon
        }

        return when (field) {
            "id" -> {
                if (!rawValue.contains('\u0000')) {
                    pendingRawId = rawValue
                    rawValue.trim().toLongOrNull()?.takeIf { it >= 0L }?.let {
                        lastEventId = it
                    }
                }
                null
            }
            "event" -> {
                pendingEventName = rawValue.trim()
                null
            }
            "data" -> {
                pendingDataLines.add(rawValue)
                null
            }
            "retry" -> {
                val retryMs = rawValue.trim().toLongOrNull()
                if (retryMs != null && retryMs >= 0L) {
                    SseDispatch.RetryHint(retryMs)
                } else {
                    null
                }
            }
            else -> null
        }
    }

    fun resetBuffer() {
        pendingRawId = null
        pendingEventName = ""
        pendingDataLines.clear()
    }
}
