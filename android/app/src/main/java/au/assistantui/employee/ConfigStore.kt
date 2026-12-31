package au.assistantui.employee

import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject
import java.security.SecureRandom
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
            prefs.edit().putLong(KEY_LAST_EVENT_ID, value).commit()
        }

    var authRole: String
        get() = prefs.getString(KEY_AUTH_ROLE, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_AUTH_ROLE, value.trim().lowercase()).commit()
        }

    var canLogout: Boolean
        get() = prefs.getBoolean(KEY_CAN_LOGOUT, false)
        set(value) {
            prefs.edit().putBoolean(KEY_CAN_LOGOUT, value).commit()
        }

    var audibleNotificationsEnabled: Boolean
        get() = prefs.getBoolean(KEY_AUDIBLE_NOTIFICATIONS_ENABLED, true)
        set(value) {
            prefs.edit().putBoolean(KEY_AUDIBLE_NOTIFICATIONS_ENABLED, value).commit()
        }

    @Synchronized
    fun getOrCreateInstallId(): String {
        val existing = prefs.getString(KEY_INSTALL_ID, "").orEmpty().trim()
        if (existing.matches(INSTALL_ID_REGEX)) {
            return existing
        }
        val bytes = ByteArray(4)
        SecureRandom().nextBytes(bytes)
        val hex = bytes.joinToString("") { "%02X".format(it) }
        val generated = "ID-$hex"
        prefs.edit().putString(KEY_INSTALL_ID, generated).commit()
        return generated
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

    var androidLatestVersionCode: Int
        get() = prefs.getInt(KEY_ANDROID_LATEST_VERSION_CODE, 0)
        set(value) {
            prefs.edit().putInt(KEY_ANDROID_LATEST_VERSION_CODE, value.coerceAtLeast(0)).apply()
        }

    var androidLatestVersionName: String
        get() = prefs.getString(KEY_ANDROID_LATEST_VERSION_NAME, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_ANDROID_LATEST_VERSION_NAME, value.trim()).apply()
        }

    var androidApkUrl: String
        get() = prefs.getString(KEY_ANDROID_APK_URL, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_ANDROID_APK_URL, value.trim()).apply()
        }

    var androidApkSha256: String
        get() = prefs.getString(KEY_ANDROID_APK_SHA256, "").orEmpty()
        set(value) {
            prefs.edit().putString(KEY_ANDROID_APK_SHA256, value.trim().lowercase()).apply()
        }

    var lastNotifiedUpdateVersionCode: Int
        get() = prefs.getInt(KEY_LAST_NOTIFIED_UPDATE_VERSION_CODE, 0)
        set(value) {
            prefs.edit().putInt(KEY_LAST_NOTIFIED_UPDATE_VERSION_CODE, value.coerceAtLeast(0)).apply()
        }

    fun getAvailableAppUpdate(installedVersionCode: Long): AppUpdateInfo? {
        val code = androidLatestVersionCode
        val name = androidLatestVersionName
        val url = androidApkUrl
        val sha = androidApkSha256
        if (code <= 0 || name.isBlank() || url.isBlank() || sha.isBlank()) return null
        val candidate = AppUpdateInfo(
            versionCode = code,
            versionName = name,
            apkUrl = url,
            sha256 = sha
        )
        return if (AppUpdatePolicy.isUpdateAvailable(installedVersionCode, candidate)) {
            candidate
        } else {
            null
        }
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
            .remove(KEY_AUTH_ROLE)
            .putBoolean(KEY_CAN_LOGOUT, false)
            .putBoolean(KEY_AUDIBLE_NOTIFICATIONS_ENABLED, true)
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
        val nextBuild = if (json.has("frontendBuildId") && !json.isNull("frontendBuildId")) {
            json.optString("frontendBuildId").trim()
        } else {
            ""
        }

        if (json.has("arrivalTriggerSmsNumbers") && !json.isNull("arrivalTriggerSmsNumbers")) {
            val numsArr = json.optJSONArray("arrivalTriggerSmsNumbers")
            val nextNumbers = mutableSetOf<String>()
            if (numsArr != null) {
                for (i in 0 until numsArr.length()) {
                    if (!numsArr.isNull(i)) {
                        val v = numsArr.optString(i).trim()
                        if (v.isNotEmpty()) nextNumbers.add(v)
                    }
                }
            }
            arrivalTriggerSmsNumbers = nextNumbers
        }

        if (json.has("arrivalTriggerSmsKeywords") && !json.isNull("arrivalTriggerSmsKeywords")) {
            val kwArr = json.optJSONArray("arrivalTriggerSmsKeywords")
            val nextKeywords = mutableListOf<String>()
            if (kwArr != null) {
                for (i in 0 until kwArr.length()) {
                    if (!kwArr.isNull(i)) {
                        val v = kwArr.optString(i).trim()
                        if (v.isNotEmpty()) nextKeywords.add(v)
                    }
                }
            }
            arrivalTriggerSmsKeywords = nextKeywords
        }

        if (json.has("newBookingChimeCount") && !json.isNull("newBookingChimeCount")) {
            newBookingChimeCount = json.optInt("newBookingChimeCount", 2).coerceIn(1, 10)
        }

        if (json.has("voiceCallEnabled") && !json.isNull("voiceCallEnabled")) {
            voiceCallEnabled = json.optBoolean("voiceCallEnabled", true)
        }

        if (json.has("voiceTriggerEnabled") && !json.isNull("voiceTriggerEnabled")) {
            voiceTriggerEnabled = json.optBoolean("voiceTriggerEnabled", false)
        }

        if (json.has("voiceTriggerPhrase") && !json.isNull("voiceTriggerPhrase")) {
            voiceTriggerPhrase = json.optString("voiceTriggerPhrase")
        }

        if (json.has("voiceTriggerMessage1") && !json.isNull("voiceTriggerMessage1")) {
            voiceTriggerMessage1 = json.optString("voiceTriggerMessage1")
        }

        if (json.has("voiceTriggerMessage2") && !json.isNull("voiceTriggerMessage2")) {
            voiceTriggerMessage2 = json.optString("voiceTriggerMessage2")
        }

        if (json.has("voiceGuardUntil") && !json.isNull("voiceGuardUntil")) {
            setVoiceGuardUntilIso(json.optString("voiceGuardUntil"))
        } else {
            voiceGuardUntilMs = 0L
        }

        if (json.has("androidLatestVersionCode")) {
            androidLatestVersionCode = if (!json.isNull("androidLatestVersionCode")) {
                json.optInt("androidLatestVersionCode", 0).coerceAtLeast(0)
            } else {
                0
            }
        }

        if (json.has("androidLatestVersionName")) {
            androidLatestVersionName = if (!json.isNull("androidLatestVersionName")) {
                json.optString("androidLatestVersionName").trim()
            } else {
                ""
            }
        }

        if (json.has("androidApkUrl")) {
            androidApkUrl = if (!json.isNull("androidApkUrl")) {
                json.optString("androidApkUrl").trim()
            } else {
                ""
            }
        }

        if (json.has("androidApkSha256")) {
            androidApkSha256 = if (!json.isNull("androidApkSha256")) {
                json.optString("androidApkSha256").trim().lowercase()
            } else {
                ""
            }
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
        private const val KEY_AUTH_ROLE = "auth_role"
        private const val KEY_CAN_LOGOUT = "can_logout"
        private const val KEY_AUDIBLE_NOTIFICATIONS_ENABLED = "audible_notifications_enabled"
        private const val KEY_INSTALL_ID = "install_id"
        private val INSTALL_ID_REGEX = Regex("^ID-[0-9A-F]{8}$")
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
        private const val KEY_ANDROID_LATEST_VERSION_CODE = "android_latest_version_code"
        private const val KEY_ANDROID_LATEST_VERSION_NAME = "android_latest_version_name"
        private const val KEY_ANDROID_APK_URL = "android_apk_url"
        private const val KEY_ANDROID_APK_SHA256 = "android_apk_sha256"
        private const val KEY_LAST_NOTIFIED_UPDATE_VERSION_CODE = "last_notified_update_version_code"

        const val DEFAULT_VOICE_TRIGGER_PHRASE = "emergency"
        const val DEFAULT_VOICE_TRIGGER_MESSAGE_1 =
            "Tori, your current location and request for assistance has been sent to Police."
        const val DEFAULT_VOICE_TRIGGER_MESSAGE_2 =
            "Monitoring continues. Help is on the way Tori."
    }
}
