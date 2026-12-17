package au.assistantui.employee

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.PowerManager
import android.util.Log
import android.webkit.JavascriptInterface
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class UserJsBridge(
    private val context: Context,
    private val configStore: ConfigStore,
    private val currentWebViewUrlProvider: () -> String?,
    private val onOpenDeviceReadiness: () -> Unit,
    private val onLogoutRequested: () -> Unit,
    private val onSetKeepScreenOn: (Boolean) -> Unit = {}
) {
    private val appContext = context.applicationContext
    private val audioManager = appContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var activeFocusRequest: AudioFocusRequest? = null

    private fun isTrustedCallerOrigin(): Boolean {
        val configuredOrigin = configStore.serverOrigin
        if (configuredOrigin.isEmpty()) return false
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) {
            return OriginValidator.matchesConfiguredOrigin(
                currentWebViewUrlProvider(),
                configuredOrigin
            )
        }
        val latch = CountDownLatch(1)
        val trusted = AtomicBoolean(false)
        android.os.Handler(android.os.Looper.getMainLooper()).post {
            try {
                trusted.set(
                    OriginValidator.matchesConfiguredOrigin(
                        currentWebViewUrlProvider(),
                        configuredOrigin
                    )
                )
            } finally {
                latch.countDown()
            }
        }
        latch.await(1500, TimeUnit.MILLISECONDS)
        return trusted.get()
    }

    /**
     * Synchronously silences any ringing hardware alarm, restores STREAM_ALARM volume,
     * claims voice communication audio focus, and switches routing between speakerphone
     * and earpiece/headset for active WebRTC voice calls.
     */
    @JavascriptInterface
    fun enterCallAudioMode(speaker: Boolean) {
        if (!isTrustedCallerOrigin()) {
            Log.w(TAG, "Blocked enterCallAudioMode from untrusted WebView origin")
            return
        }
        VoiceTriggerManager.getInstance(appContext).pauseForCall()
        AlarmEngine.getInstance(appContext).stopAndRestoreForVoiceCall()

        try {
            val focusAttrs = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build()
            val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(focusAttrs)
                .setAcceptsDelayedFocusGain(false)
                .setOnAudioFocusChangeListener { }
                .build()
            activeFocusRequest = req
            audioManager.requestAudioFocus(req)

            audioManager.mode = AudioManager.MODE_IN_COMMUNICATION
            applyCommunicationRoute(speaker)
        } catch (t: Throwable) {
            Log.e(TAG, "enterCallAudioMode($speaker) failed", t)
        }
    }

    /**
     * Releases communication audio routing and returns AudioManager to MODE_NORMAL.
     */
    @JavascriptInterface
    fun exitCallAudioMode() {
        if (!isTrustedCallerOrigin()) {
            Log.w(TAG, "Blocked exitCallAudioMode from untrusted WebView origin")
            return
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioManager.clearCommunicationDevice()
            } else {
                @Suppress("DEPRECATION")
                audioManager.isSpeakerphoneOn = false
            }
            audioManager.mode = AudioManager.MODE_NORMAL
            activeFocusRequest?.let { req ->
                audioManager.abandonAudioFocusRequest(req)
                activeFocusRequest = null
            }
        } catch (t: Throwable) {
            Log.e(TAG, "exitCallAudioMode() failed", t)
        } finally {
            VoiceTriggerManager.getInstance(appContext).resumeAfterCall()
        }
    }

    @JavascriptInterface
    fun openDeviceReadiness() {
        if (!isTrustedCallerOrigin()) {
            Log.w(TAG, "Blocked openDeviceReadiness from untrusted WebView origin")
            return
        }
        onOpenDeviceReadiness()
    }

    @JavascriptInterface
    fun openAppSetup() {
        openDeviceReadiness()
    }

    @JavascriptInterface
    fun triggerTestAlarm() {
        if (!isTrustedCallerOrigin()) {
            Log.w(TAG, "Blocked triggerTestAlarm from untrusted WebView origin")
            return
        }
        AlarmEngine.getInstance(appContext).triggerTestAlarm()
    }

    @JavascriptInterface
    fun onWebLogout() {
        if (!isTrustedCallerOrigin()) return
        onLogoutRequested()
    }

    @JavascriptInterface
    fun setKeepScreenOn(enabled: Boolean) {
        if (!isTrustedCallerOrigin()) {
            Log.w(TAG, "Blocked setKeepScreenOn from untrusted WebView origin")
            return
        }
        onSetKeepScreenOn(enabled)
    }

    @JavascriptInterface
    fun refreshVoiceTrigger() {
        refreshVoiceTrigger(null)
    }

    @JavascriptInterface
    fun refreshVoiceTrigger(voiceGuardUntilIso: String?) {
        if (!isTrustedCallerOrigin()) {
            Log.w(TAG, "Blocked refreshVoiceTrigger from untrusted WebView origin")
            return
        }
        configStore.setVoiceGuardUntilIso(voiceGuardUntilIso)
        try {
            UserEventForegroundService.refreshVoiceTrigger(appContext)
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to refresh voice trigger service from JS bridge", t)
        }
    }

    @JavascriptInterface
    fun getNativeStatusJson(): String {
        if (!isTrustedCallerOrigin()) {
            return JSONObject().put("authorized", false).toString()
        }
        return buildReadinessStatusJson(appContext, configStore).toString()
    }

    private fun applyCommunicationRoute(speaker: Boolean) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val devices = audioManager.availableCommunicationDevices
            val targetDevice = if (speaker) {
                devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
            } else {
                devices.firstOrNull {
                    it.type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
                        it.type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES ||
                        it.type == AudioDeviceInfo.TYPE_USB_HEADSET ||
                        it.type == AudioDeviceInfo.TYPE_BLE_HEADSET ||
                        it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                } ?: devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_EARPIECE }
            }
            if (targetDevice != null) {
                audioManager.setCommunicationDevice(targetDevice)
            } else if (!speaker) {
                audioManager.clearCommunicationDevice()
            }
        } else {
            @Suppress("DEPRECATION")
            audioManager.isSpeakerphoneOn = speaker
        }
    }

    companion object {
        private const val TAG = "UserJsBridge"

        fun buildReadinessStatusJson(context: Context, configStore: ConfigStore): JSONObject {
            val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val pm = context.getSystemService(Context.POWER_SERVICE) as PowerManager

            val postNotifPerm = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                ContextCompat.checkSelfPermission(
                    context,
                    Manifest.permission.POST_NOTIFICATIONS
                ) == PackageManager.PERMISSION_GRANTED
            } else {
                true
            }
            val notificationsGranted = postNotifPerm &&
                NotificationManagerCompat.from(context).areNotificationsEnabled()

            val smsGranted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.RECEIVE_SMS
            ) == PackageManager.PERMISSION_GRANTED

            val micGranted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.RECORD_AUDIO
            ) == PackageManager.PERMISSION_GRANTED

            val dndPolicyGranted = nm.isNotificationPolicyAccessGranted

            val canUseFullScreenIntent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                nm.canUseFullScreenIntent()
            } else {
                true
            }

            val batteryUnrestricted = pm.isIgnoringBatteryOptimizations(context.packageName)

            return JSONObject().apply {
                put("platform", "android")
                put("sdkInt", Build.VERSION.SDK_INT)
                put("serverOrigin", configStore.serverOrigin)
                put("frontendBuildId", configStore.frontendBuildId)
                put("sseConnected", configStore.sseConnected)
                put("notificationsGranted", notificationsGranted)
                put("smsGranted", smsGranted)
                put("micGranted", micGranted)
                put("dndPolicyGranted", dndPolicyGranted)
                put("canUseFullScreenIntent", canUseFullScreenIntent)
                put("batteryUnrestricted", batteryUnrestricted)
                put(
                    "allReady",
                    notificationsGranted &&
                        smsGranted &&
                        micGranted &&
                        dndPolicyGranted &&
                        canUseFullScreenIntent &&
                        batteryUnrestricted
                )
            }
        }
    }
}
