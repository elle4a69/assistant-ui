package au.assistantui.employee

import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

enum class AlertBehavior(val wireValue: String) {
    BURST("burst"),
    CONTINUOUS_UNTIL_ACK("continuous_until_ack"),
    SILENCE("silence");

    companion object {
        fun fromWire(value: String?): AlertBehavior? {
            return when (value?.trim()?.lowercase(Locale.ROOT)) {
                "burst" -> BURST
                "continuous_until_ack", "continuous" -> CONTINUOUS_UNTIL_ACK
                "silence" -> SILENCE
                else -> null
            }
        }
    }
}

data class DeclarativeAlertEnvelope(
    val alertId: String,
    val eventId: Long? = null,
    val eventType: String = "alert",
    val category: String = "general",
    val behavior: AlertBehavior,
    val burstCount: Int = 2,
    val forceMaxAlarmVolume: Boolean = true,
    val title: String = "",
    val bodyLines: List<String> = emptyList(),
    val ackEndpoint: String? = null,
    val deepLinkPath: String = "/bookings",
    val targetAlertId: String? = null,
    val alertMode: String? = null,
    val allowAck: Boolean = true,
    val maxDurationMs: Long? = null
) {
    fun toJsonString(): String {
        val obj = JSONObject()
        obj.put("alertId", alertId)
        if (eventId != null) obj.put("eventId", eventId)
        obj.put("eventType", eventType)
        obj.put("category", category)
        obj.put("behavior", behavior.wireValue)
        obj.put("burstCount", burstCount)
        obj.put("forceMaxAlarmVolume", forceMaxAlarmVolume)
        obj.put("title", title)
        val arr = JSONArray()
        bodyLines.forEach { arr.put(it) }
        obj.put("bodyLines", arr)
        if (!ackEndpoint.isNullOrBlank()) obj.put("ackEndpoint", ackEndpoint)
        obj.put("deepLinkPath", deepLinkPath)
        if (!targetAlertId.isNullOrBlank()) obj.put("targetAlertId", targetAlertId)
        if (!alertMode.isNullOrBlank()) obj.put("alertMode", alertMode)
        obj.put("allowAck", allowAck)
        if (maxDurationMs != null && maxDurationMs > 0L) obj.put("maxDurationMs", maxDurationMs)
        return obj.toString()
    }

    companion object {
        fun fromJsonString(rawJson: String): DeclarativeAlertEnvelope {
            val obj = JSONObject(rawJson)
            val lines = mutableListOf<String>()
            val bodyArr = obj.optJSONArray("bodyLines")
            if (bodyArr != null) {
                for (i in 0 until bodyArr.length()) {
                    val line = bodyArr.optString(i).trim()
                    if (line.isNotEmpty()) {
                        lines.add(PhoneNormalizer.redactPhoneNumbers(line))
                    }
                }
            }
            val behavior = AlertBehavior.fromWire(obj.optString("behavior"))
                ?: throw IllegalArgumentException("Unsupported or missing alert behavior in envelope")
            val alertId = obj.optString("alertId").trim()
            if (alertId.isEmpty() && behavior != AlertBehavior.SILENCE) {
                throw IllegalArgumentException("Alert envelope missing alertId")
            }
            val rawDeepLink = obj.optString("deepLinkPath", "/bookings").trim()
            val safeDeepLink = if (rawDeepLink.startsWith("/")) rawDeepLink else "/bookings"
            val rawAck = obj.optString("ackEndpoint", "").trim().takeIf { it.startsWith("/") }
            val alertMode = obj.optString("alertMode", "").trim().ifEmpty { null }
            val allowAck = if (obj.has("allowAck") && !obj.isNull("allowAck")) {
                obj.optBoolean("allowAck", alertMode != "require_message")
            } else {
                alertMode != "require_message"
            }
            val maxDurationMs = if (obj.has("maxDurationMs") && !obj.isNull("maxDurationMs")) {
                obj.optLong("maxDurationMs").takeIf { it > 0L }
            } else {
                null
            }
            return DeclarativeAlertEnvelope(
                alertId = alertId.ifEmpty { obj.optString("targetAlertId", "silence") },
                eventId = if (obj.has("eventId") && !obj.isNull("eventId")) obj.optLong("eventId") else null,
                eventType = obj.optString("eventType", "alert"),
                category = obj.optString("category", "general"),
                behavior = behavior,
                burstCount = obj.optInt("burstCount", 2).coerceIn(1, 10),
                forceMaxAlarmVolume = obj.optBoolean("forceMaxAlarmVolume", true),
                title = PhoneNormalizer.redactPhoneNumbers(obj.optString("title", "Employee Alert")),
                bodyLines = lines,
                ackEndpoint = rawAck,
                deepLinkPath = safeDeepLink,
                targetAlertId = obj.optString("targetAlertId", "").trim().ifEmpty { null },
                alertMode = alertMode,
                allowAck = allowAck,
                maxDurationMs = maxDurationMs
            )
        }
    }
}

sealed class ServerSseAction {
    data class Alert(val envelope: DeclarativeAlertEnvelope) : ServerSseAction()
    data class UiReload(val frontendBuildId: String?, val reason: String) : ServerSseAction()
    data class ConfigUpdated(val configVersion: Int?) : ServerSseAction()
    data object CalendarRefresh : ServerSseAction()
    data class CallUpdated(
        val sessionId: String?,
        val callId: String?,
        val status: String?
    ) : ServerSseAction()
}

object EmployeeEventDecoder {

    /**
     * Decodes a W3C SSE message emitted by `/api/employee/events` into one or more
     * hardware/WebView actions. Throws org.json.JSONException on malformed JSON so
     * callers log diagnostics rather than silently masking corrupt frames.
     */
    fun decode(
        message: SseDispatch.Message,
        defaultNewBookingChimeCount: Int = 2
    ): List<ServerSseAction> {
        val json = JSONObject(message.data)
        val effectiveEventType = json.optString("eventType")
            .ifBlank { json.optString("type") }
            .ifBlank { message.event }
            .trim()
            .lowercase(Locale.ROOT)

        val actions = mutableListOf<ServerSseAction>()

        when (effectiveEventType) {
            "ui_reload" -> {
                val buildId = json.optString("frontendBuildId").trim().ifEmpty { null }
                val reason = json.optString("reason", "server_deploy")
                actions.add(ServerSseAction.UiReload(buildId, reason))
                return actions
            }
            "config_updated" -> {
                val version = if (json.has("configVersion")) json.optInt("configVersion") else null
                actions.add(ServerSseAction.ConfigUpdated(version))
                return actions
            }
            "calendar_refresh" -> {
                actions.add(ServerSseAction.CalendarRefresh)
                return actions
            }
        }

        if (effectiveEventType == "call_updated") {
            val sessionId = json.optString("sessionId").trim().ifEmpty { null }
            val callId = json.optString("callId").trim().ifEmpty { null }
            val status = json.optString("status").trim().lowercase(Locale.ROOT).ifEmpty { null }
            if (callId != null && status in setOf("connected", "declined", "ended", "missed", "closed")) {
                actions.add(
                    ServerSseAction.Alert(
                        DeclarativeAlertEnvelope(
                            alertId = "call:$callId",
                            eventId = message.id,
                            eventType = effectiveEventType,
                            category = "incoming_call",
                            behavior = AlertBehavior.SILENCE,
                            targetAlertId = "call:$callId"
                        )
                    )
                )
            }
            val explicitBehavior = AlertBehavior.fromWire(json.optString("behavior"))
            if (explicitBehavior != null && explicitBehavior != AlertBehavior.SILENCE) {
                actions.add(ServerSseAction.Alert(parseAlertFromJson(json, message.id, effectiveEventType, explicitBehavior, defaultNewBookingChimeCount)))
            }
            actions.add(ServerSseAction.CallUpdated(sessionId = sessionId, callId = callId, status = status))
            return actions
        }

        val resolvedBehavior = AlertBehavior.fromWire(json.optString("behavior"))
            ?: inferBehaviorFromEventType(effectiveEventType)

        if (resolvedBehavior != null) {
            actions.add(
                ServerSseAction.Alert(
                    parseAlertFromJson(
                        json = json,
                        eventId = message.id,
                        effectiveEventType = effectiveEventType,
                        behavior = resolvedBehavior,
                        defaultNewBookingChimeCount = defaultNewBookingChimeCount
                    )
                )
            )
        }

        return actions
    }

    private fun inferBehaviorFromEventType(eventType: String): AlertBehavior? {
        return when (eventType) {
            "silence", "arrival_acknowledged", "arrival_closed" -> AlertBehavior.SILENCE
            "new_booking", "arrival_message", "booking_created" -> AlertBehavior.BURST
            "arrival_activated", "arrival_repeat", "arrival", "incoming_call" -> AlertBehavior.CONTINUOUS_UNTIL_ACK
            else -> null
        }
    }

    private fun parseAlertFromJson(
        json: JSONObject,
        eventId: Long?,
        effectiveEventType: String,
        behavior: AlertBehavior,
        defaultNewBookingChimeCount: Int
    ): DeclarativeAlertEnvelope {
        val sessionId = json.optString("sessionId").trim().ifEmpty { null }
        val callId = json.optString("callId").trim().ifEmpty { null }

        val targetAlertId = json.optString("targetAlertId").trim()
            .ifEmpty { json.optString("alertId").trim() }
            .ifEmpty {
                when {
                    callId != null -> "call:$callId"
                    sessionId != null -> "arrival:$sessionId"
                    else -> ""
                }
            }
            .ifEmpty { null }

        val alertId = json.optString("alertId").trim()
            .ifEmpty { targetAlertId.orEmpty() }
            .ifEmpty { "$effectiveEventType:${eventId ?: System.currentTimeMillis()}" }

        val category = json.optString("category").trim().ifEmpty {
            when (effectiveEventType) {
                "incoming_call" -> "incoming_call"
                "arrival_message" -> "arrival_message"
                "new_booking", "booking_created" -> "new_booking"
                "arrival_activated", "arrival_repeat", "arrival" -> "arrival"
                else -> "general"
            }
        }

        val bodyLines = mutableListOf<String>()
        val bodyArr = json.optJSONArray("bodyLines")
        if (bodyArr != null) {
            for (i in 0 until bodyArr.length()) {
                val item = bodyArr.optString(i).trim()
                if (item.isNotEmpty()) {
                    bodyLines.add(PhoneNormalizer.redactPhoneNumbers(item))
                }
            }
        } else {
            val fallbackBody = json.optString("body").ifBlank { json.optString("message") }.trim()
            if (fallbackBody.isNotEmpty()) {
                bodyLines.add(PhoneNormalizer.redactPhoneNumbers(fallbackBody))
            }
        }

        val defaultBurst = if (category == "arrival_message") 1 else defaultNewBookingChimeCount
        val burstCount = json.optInt("burstCount", defaultBurst).coerceIn(1, 10)
        val forceMaxVolume = json.optBoolean("forceMaxAlarmVolume", true)

        val defaultTitle = when (category) {
            "incoming_call" -> "Incoming Customer Call"
            "arrival" -> "Customer Has Arrived"
            "arrival_message" -> "New Arrival Message"
            "new_booking" -> "New Booking Confirmed"
            else -> "Employee Alert"
        }
        val title = PhoneNormalizer.redactPhoneNumbers(
            json.optString("title").trim().ifEmpty { defaultTitle }
        )

        val defaultDeepLink = if (sessionId != null) "/arrivals?session=$sessionId" else if (category == "new_booking") "/bookings" else "/arrivals"
        val rawDeepLink = json.optString("deepLinkPath").trim().ifEmpty { defaultDeepLink }
        val safeDeepLink = if (rawDeepLink.startsWith("/")) rawDeepLink else defaultDeepLink

        val defaultAckEndpoint = if (category == "arrival" && sessionId != null) {
            "/api/arrival/admin/sessions/$sessionId/acknowledge"
        } else {
            ""
        }
        val rawAck = json.optString("ackEndpoint").trim().ifEmpty { defaultAckEndpoint }
        val safeAck = rawAck.takeIf { it.startsWith("/") }
        val alertMode = json.optString("alertMode", "").trim().ifEmpty { null }
        val allowAck = if (json.has("allowAck") && !json.isNull("allowAck")) {
            json.optBoolean("allowAck", alertMode != "require_message")
        } else {
            alertMode != "require_message"
        }
        val maxDurationMs = if (json.has("maxDurationMs") && !json.isNull("maxDurationMs")) {
            json.optLong("maxDurationMs").takeIf { it > 0L }
        } else {
            null
        }

        return DeclarativeAlertEnvelope(
            alertId = alertId,
            eventId = eventId,
            eventType = effectiveEventType,
            category = category,
            behavior = behavior,
            burstCount = burstCount,
            forceMaxAlarmVolume = forceMaxVolume,
            title = title,
            bodyLines = bodyLines,
            ackEndpoint = safeAck,
            deepLinkPath = safeDeepLink,
            targetAlertId = targetAlertId,
            alertMode = alertMode,
            allowAck = allowAck,
            maxDurationMs = maxDurationMs
        )
    }
}
