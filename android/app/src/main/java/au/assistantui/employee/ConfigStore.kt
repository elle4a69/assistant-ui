package au.assistantui.employee

import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant

data class AppConfigSyncResult(
    val frontendBuildChanged: Boolean,
    val previousBuildId: String,
    val currentBuildId: String
)

class ConfigStore(context: Context) : VolumePersistence, PendingAckPersistence {

    private val pendingAckLock = Any()

    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences(
        PREFS_NAME,
        Context.MODE_PRIVATE
    )

    var serverOrigin: String
        get() = prefs.getString(KEY_SERVER_ORIGIN, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_SERVER_ORIGIN, value.trim()).commit()
        }

    var userUsername: String
        get() {
            val current = prefs.getString(KEY_USER_USERNAME, "").orEmpty()
            if (current.isNotEmpty()) return current
            val legacy = prefs.getString(KEY_LEGACY_EMPLOYEE_USERNAME, "").orEmpty()
            if (legacy.isNotEmpty()) {
                prefs.edit().putString(KEY_USER_USERNAME, legacy).apply()
            }
            return legacy
        }
        set(value) {
            prefs.edit().putString(KEY_USER_USERNAME, value.trim()).apply()
        }

    var sessionCookieValue: String
        get() = prefs.getString(KEY_SESSION_COOKIE, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_SESSION_COOKIE, value.trim()).commit()
        }

    var lastEventId: Long
        get() = prefs.getLong(KEY_LAST_EVENT_ID, -1L)
        set(value) {
            prefs.edit().putLong(KEY_LAST_EVENT_ID, value).apply()
        }

    var frontendBuildId: String
        get() = prefs.getString(KEY_FRONTEND_BUILD_ID, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_FRONTEND_BUILD_ID, value.trim()).commit()
        }

    var arrivalTriggerSmsNumbers: Set<String>
        get() {
            val raw = prefs.getString(KEY_SMS_NUMBERS_JSON, "[]").orEmpty()
            return try {
                val arr = JSONArray(raw)
                buildSet {
                    for (i in 0 until arr.length()) {
                        val item = arr.optString(i).trim()
                        if (item.isNotEmpty()) add(item)
                    }
                }
            } catch (_: Exception) {
                emptySet()
            }
        }
        set(value) {
            val arr = JSONArray()
            value.map { it.trim() }.filter { it.isNotEmpty() }.forEach { arr.put(it) }
            prefs.edit().putString(KEY_SMS_NUMBERS_JSON, arr.toString()).commit()
        }

    var arrivalTriggerSmsKeywords: List<String>
        get() {
            val raw = prefs.getString(KEY_SMS_KEYWORDS_JSON, "[]").orEmpty()
            return try {
                val arr = JSONArray(raw)
                buildList {
                    for (i in 0 until arr.length()) {
                        val item = arr.optString(i).trim()
                        if (item.isNotEmpty()) add(item)
                    }
                }
            } catch (_: Exception) {
                emptyList()
            }
        }
        set(value) {
            val arr = JSONArray()
            value.map { it.trim() }.filter { it.isNotEmpty() }.forEach { arr.put(it) }
            prefs.edit().putString(KEY_SMS_KEYWORDS_JSON, arr.toString()).commit()
        }

    var newBookingChimeCount: Int
        get() = prefs.getInt(KEY_NEW_BOOKING_CHIME_COUNT, 2).coerceIn(1, 10)
        set(value) {
            prefs.edit().putInt(KEY_NEW_BOOKING_CHIME_COUNT, value.coerceIn(1, 10)).apply()
        }

    var voiceCallEnabled: Boolean
        get() = prefs.getBoolean(KEY_VOICE_CALL_ENABLED, true)
        set(value) {
            prefs.edit().putBoolean(KEY_VOICE_CALL_ENABLED, value).apply()
        }

    var voiceTriggerEnabled: Boolean
        get() = prefs.getBoolean(KEY_VOICE_TRIGGER_ENABLED, false)
        set(value) {
            prefs.edit().putBoolean(KEY_VOICE_TRIGGER_ENABLED, value).commit()
        }

    var voiceTriggerPhrase: String
        get() = prefs.getString(KEY_VOICE_TRIGGER_PHRASE, DEFAULT_VOICE_TRIGGER_PHRASE)
            ?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: DEFAULT_VOICE_TRIGGER_PHRASE
        set(value) {
            val normalized = value.trim().ifEmpty { DEFAULT_VOICE_TRIGGER_PHRASE }
            prefs.edit().putString(KEY_VOICE_TRIGGER_PHRASE, normalized).commit()
        }

    var voiceTriggerMessage1: String
        get() = prefs.getString(KEY_VOICE_TRIGGER_MESSAGE_1, DEFAULT_VOICE_TRIGGER_MESSAGE_1)
            ?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: DEFAULT_VOICE_TRIGGER_MESSAGE_1
        set(value) {
            val normalized = value.trim().ifEmpty { DEFAULT_VOICE_TRIGGER_MESSAGE_1 }
            prefs.edit().putString(KEY_VOICE_TRIGGER_MESSAGE_1, normalized).commit()
        }

    var voiceTriggerMessage2: String
        get() = prefs.getString(KEY_VOICE_TRIGGER_MESSAGE_2, DEFAULT_VOICE_TRIGGER_MESSAGE_2)
            ?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: DEFAULT_VOICE_TRIGGER_MESSAGE_2
        set(value) {
            val normalized = value.trim().ifEmpty { DEFAULT_VOICE_TRIGGER_MESSAGE_2 }
            prefs.edit().putString(KEY_VOICE_TRIGGER_MESSAGE_2, normalized).commit()
        }

    var voiceGuardUntilMs: Long
        get() = prefs.getLong(KEY_VOICE_GUARD_UNTIL_MS, 0L)
        set(value) {
            prefs.edit().putLong(KEY_VOICE_GUARD_UNTIL_MS, value.coerceAtLeast(0L)).commit()
        }

    fun isVoiceGuardActiveNow(nowMs: Long = System.currentTimeMillis()): Boolean =
        voiceGuardUntilMs > nowMs

    fun setVoiceGuardUntilIso(iso: String?) {
        val trimmed = iso?.trim()
        if (trimmed.isNullOrEmpty() || trimmed.equals("null", ignoreCase = true)) {
            voiceGuardUntilMs = 0L
            return
        }
        voiceGuardUntilMs = try {
            Instant.parse(trimmed).toEpochMilli().coerceAtLeast(0L)
        } catch (_: Exception) {
            0L
        }
    }

    var sseConnected: Boolean
        get() = prefs.getBoolean(KEY_SSE_CONNECTED, false)
        set(value) {
            prefs.edit().putBoolean(KEY_SSE_CONNECTED, value).apply()
        }

    var firstReadinessPromptShown: Boolean
        get() = prefs.getBoolean(KEY_FIRST_READINESS_SHOWN, false)
        set(value) {
            prefs.edit().putBoolean(KEY_FIRST_READINESS_SHOWN, value).apply()
        }

    var activeAlertEnvelope: DeclarativeAlertEnvelope?
        get() {
            val raw = prefs.getString(KEY_ACTIVE_ALERT_JSON, null) ?: return null
            return try {
                DeclarativeAlertEnvelope.fromJsonString(raw)
            } catch (_: Exception) {
                null
            }
        }
        set(value) {
            if (value == null) {
                prefs.edit().remove(KEY_ACTIVE_ALERT_JSON).commit()
            } else {
                prefs.edit().putString(KEY_ACTIVE_ALERT_JSON, value.toJsonString()).commit()
            }
        }

    fun hasAuthenticatedSession(): Boolean {
        return serverOrigin.isNotEmpty() && sessionCookieValue.isNotEmpty()
    }

    fun clearSession() {
        prefs.edit()
            .remove(KEY_SESSION_COOKIE)
            .putLong(KEY_LAST_EVENT_ID, -1L)
            .putBoolean(KEY_SSE_CONNECTED, false)
            .putLong(KEY_VOICE_GUARD_UNTIL_MS, 0L)
            .remove(KEY_ACTIVE_ALERT_JSON)
            .commit()
        clearPendingAcks()
    }

    override fun loadPendingAcks(): List<PendingAckEntry> = synchronized(pendingAckLock) {
        val raw = prefs.getString(KEY_PENDING_ACKS_JSON, null) ?: return emptyList()
        return try {
            val arr = JSONArray(raw)
            buildList {
                for (i in 0 until arr.length()) {
                    val obj = arr.optJSONObject(i) ?: continue
                    val alertId = obj.optString("alertId").trim()
                    val ackEndpoint = obj.optString("ackEndpoint").trim()
                    val enqueuedAtMs = obj.optLong("enqueuedAtMs", 0L)
                    val attemptCount = obj.optInt("attemptCount", 0).coerceAtLeast(0)
                    if (alertId.isNotEmpty() && ackEndpoint.isNotEmpty()) {
                        add(
                            PendingAckEntry(
                                alertId = alertId,
                                ackEndpoint = ackEndpoint,
                                enqueuedAtMs = enqueuedAtMs,
                                attemptCount = attemptCount
                            )
                        )
                    }
                }
            }
        } catch (_: Exception) {
            emptyList()
        }
    }

    override fun savePendingAcks(entries: List<PendingAckEntry>): Boolean = synchronized(pendingAckLock) {
        val arr = JSONArray()
        for (entry in entries) {
            val obj = JSONObject()
                .put("alertId", entry.alertId)
                .put("ackEndpoint", entry.ackEndpoint)
                .put("enqueuedAtMs", entry.enqueuedAtMs)
                .put("attemptCount", entry.attemptCount)
            arr.put(obj)
        }
        return prefs.edit()
            .putString(KEY_PENDING_ACKS_JSON, arr.toString())
            .commit()
    }

    override fun clearPendingAcks(): Boolean = synchronized(pendingAckLock) {
        return prefs.edit()
            .remove(KEY_PENDING_ACKS_JSON)
            .commit()
    }

    override fun getPreOverrideAlarmVolume(): Int {
        return prefs.getInt(
            KEY_PRE_OVERRIDE_ALARM_VOLUME,
            VolumeOverrideTracker.NO_OVERRIDE_SENTINEL
        )
    }

    override fun commitPreOverrideAlarmVolume(volume: Int): Boolean {
        return prefs.edit()
            .putInt(KEY_PRE_OVERRIDE_ALARM_VOLUME, volume)
            .commit()
    }

    /**
     * Synchronizes local preferences from `/api/user/app-config`.
     */
    fun syncFromAppConfigJson(json: JSONObject): AppConfigSyncResult {
        val previousBuild = frontendBuildId
        val nextBuild = json.optString("frontendBuildId").trim()

        if (json.has("arrivalTriggerSmsNumbers")) {
            val numsArr = json.optJSONArray("arrivalTriggerSmsNumbers")
            val nextNumbers = mutableSetOf<String>()
            if (numsArr != null) {
                for (i in 0 until numsArr.length()) {
                    val v = numsArr.optString(i).trim()
                    if (v.isNotEmpty()) nextNumbers.add(v)
                }
            }
            arrivalTriggerSmsNumbers = nextNumbers
        }

        if (json.has("arrivalTriggerSmsKeywords")) {
            val kwArr = json.optJSONArray("arrivalTriggerSmsKeywords")
            val nextKeywords = mutableListOf<String>()
            if (kwArr != null) {
                for (i in 0 until kwArr.length()) {
                    val v = kwArr.optString(i).trim()
                    if (v.isNotEmpty()) nextKeywords.add(v)
                }
            }
            arrivalTriggerSmsKeywords = nextKeywords
        }

        if (json.has("newBookingChimeCount")) {
            newBookingChimeCount = json.optInt("newBookingChimeCount", 2).coerceIn(1, 10)
        }

        if (json.has("voiceCallEnabled")) {
            voiceCallEnabled = json.optBoolean("voiceCallEnabled", true)
        }

        if (json.has("voiceTriggerEnabled")) {
            voiceTriggerEnabled = json.optBoolean("voiceTriggerEnabled", false)
        }

        if (json.has("voiceTriggerPhrase")) {
            voiceTriggerPhrase = json.optString("voiceTriggerPhrase")
        }

        if (json.has("voiceTriggerMessage1")) {
            voiceTriggerMessage1 = json.optString("voiceTriggerMessage1")
        }

        if (json.has("voiceTriggerMessage2")) {
            voiceTriggerMessage2 = json.optString("voiceTriggerMessage2")
        }

        if (json.has("voiceGuardUntil") && !json.isNull("voiceGuardUntil")) {
            setVoiceGuardUntilIso(json.optString("voiceGuardUntil"))
        } else {
            voiceGuardUntilMs = 0L
        }

        if (nextBuild.isNotEmpty()) {
            frontendBuildId = nextBuild
        }

        val buildChanged = previousBuild.isNotEmpty() &&
            nextBuild.isNotEmpty() &&
            previousBuild != nextBuild

        return AppConfigSyncResult(
            frontendBuildChanged = buildChanged,
            previousBuildId = previousBuild,
            currentBuildId = nextBuild
        )
    }

    companion object {
        const val AUTH_COOKIE_NAME = "assistant_ui_admin_session"
        private const val PREFS_NAME = "assistant_employee_shell_prefs"

        private const val KEY_SERVER_ORIGIN = "server_origin"
        private const val KEY_USER_USERNAME = "user_username"
        private const val KEY_LEGACY_EMPLOYEE_USERNAME = "employee_username"
        private const val KEY_SESSION_COOKIE = "session_cookie"
        private const val KEY_LAST_EVENT_ID = "last_event_id"
        private const val KEY_FRONTEND_BUILD_ID = "frontend_build_id"
        private const val KEY_SMS_NUMBERS_JSON = "arrival_trigger_sms_numbers"
        private const val KEY_SMS_KEYWORDS_JSON = "arrival_trigger_sms_keywords"
        private const val KEY_NEW_BOOKING_CHIME_COUNT = "new_booking_chime_count"
        private const val KEY_VOICE_CALL_ENABLED = "voice_call_enabled"
        private const val KEY_VOICE_TRIGGER_ENABLED = "voice_trigger_enabled"
        private const val KEY_VOICE_TRIGGER_PHRASE = "voice_trigger_phrase"
        private const val KEY_VOICE_TRIGGER_MESSAGE_1 = "voice_trigger_message_1"
        private const val KEY_VOICE_TRIGGER_MESSAGE_2 = "voice_trigger_message_2"
        private const val KEY_VOICE_GUARD_UNTIL_MS = "voice_guard_until_ms"
        private const val KEY_SSE_CONNECTED = "sse_connected"
        private const val KEY_FIRST_READINESS_SHOWN = "first_readiness_shown"
        private const val KEY_ACTIVE_ALERT_JSON = "active_alert_json"
        private const val KEY_PRE_OVERRIDE_ALARM_VOLUME = "pre_override_alarm_volume"
        private const val KEY_PENDING_ACKS_JSON = "pending_acks_json"

        const val DEFAULT_VOICE_TRIGGER_PHRASE = "emergency"
        const val DEFAULT_VOICE_TRIGGER_MESSAGE_1 =
            "Tori, your current location and request for assistance has been sent to Police."
        const val DEFAULT_VOICE_TRIGGER_MESSAGE_2 =
            "Monitoring continues. Help is on the way Tori."
    }
}
