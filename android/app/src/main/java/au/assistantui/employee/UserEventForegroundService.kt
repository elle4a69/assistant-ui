package au.assistantui.employee

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.core.content.pm.PackageInfoCompat
import okhttp3.Call
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

class UserEventForegroundService : Service() {

    private lateinit var configStore: ConfigStore
    private lateinit var powerManager: PowerManager
    private lateinit var connectivityManager: ConnectivityManager
    private lateinit var notificationManager: NotificationManager

    private val running = AtomicBoolean(false)
    private val activeSseCall = AtomicReference<Call?>(null)
    private val reconnectLock = Object()
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var sseWorkerThread: Thread? = null

    @Volatile
    private var lastActiveNetworkHandle: Long = -1L

    @Volatile
    private var micFgsGranted: Boolean = false

    @Volatile
    private var baseMonitorStatusText: String = "Monitoring bookings, arrivals & calls"

    private var guardExpiryRunnable: Runnable? = null

    private val sseClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(SSE_READ_TIMEOUT_MS, TimeUnit.MILLISECONDS)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private val configHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            val handle = network.networkHandle
            val previous = lastActiveNetworkHandle
            lastActiveNetworkHandle = handle
            if (previous != handle) {
                Log.i(TAG, "Network available/changed ($handle); waking SSE monitor")
                interruptCurrentCallAndWakeReconnect()
            }
        }

        override fun onLost(network: Network) {
            if (network.networkHandle == lastActiveNetworkHandle) {
                Log.i(TAG, "Active network lost; cancelling half-open SSE socket")
                configStore.sseConnected = false
                interruptCurrentCallAndWakeReconnect()
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        AppDiagnosticsReporter.flushPendingReports(applicationContext)
        configStore = ConfigStore(this)
        powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
        connectivityManager = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        notificationManager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

        ensureMonitorNotificationChannel()
        AlarmEngine.getInstance(this).recoverStaleVolumeIfNeeded()
        VoiceTriggerManager.getInstance(this).setOnStateChangedListener {
            mainHandler.post {
                if (running.get()) {
                    updateMonitorNotificationFromState()
                }
            }
        }

        try {
            connectivityManager.registerDefaultNetworkCallback(networkCallback)
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to register default network callback", t)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action
        if (action == ACTION_CANCEL_VOICE_ALERT) {
            VoiceTriggerManager.getInstance(this).cancelCountdown()
        } else if (action == ACTION_REFRESH_VOICE_TRIGGER) {
            scheduleVoiceGuardExpiryOnMainThread()
        }

        promoteToForeground()

        when (action) {
            ACTION_STOP_SERVICE -> {
                stopMonitorAndSelf()
                return START_NOT_STICKY
            }
            ACTION_ACK_ALERT -> {
                val rawJson = intent.getStringExtra(AlarmEngine.EXTRA_ENVELOPE_JSON)
                val env = rawJson?.let {
                    try {
                        DeclarativeAlertEnvelope.fromJsonString(it)
                    } catch (_: Exception) {
                        null
                    }
                } ?: configStore.activeAlertEnvelope
                AlarmEngine.getInstance(this).acknowledgeAlert(env, postAckEndpoint = true)
                if (!configStore.hasAuthenticatedSession()) {
                    stopMonitorAndSelf()
                    return START_NOT_STICKY
                }
            }
            ACTION_OFFLINE_SMS_ALERT -> {
                acquireBoundedWakeLock(ALERT_WAKE_LOCK_TIMEOUT_MS, "AssistantUI:OfflineSmsAlert")
                val rawJson = intent.getStringExtra(AlarmEngine.EXTRA_ENVELOPE_JSON)
                if (!rawJson.isNullOrBlank()) {
                    try {
                        val env = DeclarativeAlertEnvelope.fromJsonString(rawJson)
                        AlarmEngine.getInstance(this).handleEnvelope(env)
                    } catch (e: Exception) {
                        Log.e(TAG, "Failed to parse offline SMS alert envelope", e)
                    }
                }
                if (!configStore.hasAuthenticatedSession()) {
                    return START_NOT_STICKY
                }
            }
            ACTION_CANCEL_VOICE_ALERT -> {
                if (!configStore.hasAuthenticatedSession()) {
                    stopMonitorAndSelf()
                    return START_NOT_STICKY
                }
            }
            ACTION_REFRESH_VOICE_TRIGGER -> {
                // Handled prior to promoteToForeground() and finalized below.
            }
        }

        if (!configStore.hasAuthenticatedSession()) {
            Log.w(TAG, "No authenticated user session in ConfigStore; stopping foreground service.")
            stopMonitorAndSelf()
            return START_NOT_STICKY
        }

        scheduleVoiceGuardExpiryOnMainThread()
        syncVoiceTriggerFromConfig()
        updateMonitorNotificationFromState()
        ensureSseWorkerRunning()
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onTaskRemoved(rootIntent: Intent?) {
        AppDiagnosticsReporter.reportTaskRemoved(applicationContext)
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        running.set(false)
        configStore.sseConnected = false
        cancelVoiceGuardExpiryOnMainThread()
        VoiceTriggerManager.getInstance(this).setOnStateChangedListener(null)
        VoiceTriggerManager.getInstance(this).shutdown()
        interruptCurrentCallAndWakeReconnect()
        try {
            connectivityManager.unregisterNetworkCallback(networkCallback)
        } catch (_: Exception) {
        }
        super.onDestroy()
    }

    private fun promoteToForeground(statusText: String? = null) {
        val hasMicPermission = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        val wantsMicFgs = configStore.voiceTriggerEnabled &&
            configStore.isVoiceGuardActiveNow() &&
            hasMicPermission

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            if (wantsMicFgs) {
                val notification = buildMonitorNotification(statusText ?: computeMonitorStatusText())
                val fgsType = ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE or
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                try {
                    ServiceCompat.startForeground(this, FGS_NOTIFICATION_ID, notification, fgsType)
                    micFgsGranted = true
                } catch (e: SecurityException) {
                    Log.w(TAG, "Microphone FGS promotion denied; falling back to SPECIAL_USE", e)
                    micFgsGranted = false
                    ServiceCompat.startForeground(
                        this,
                        FGS_NOTIFICATION_ID,
                        buildMonitorNotification(VOICE_ALERT_PAUSED_TEXT),
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                    )
                } catch (e: IllegalStateException) {
                    Log.w(TAG, "Microphone FGS promotion illegal state; falling back to SPECIAL_USE", e)
                    micFgsGranted = false
                    ServiceCompat.startForeground(
                        this,
                        FGS_NOTIFICATION_ID,
                        buildMonitorNotification(VOICE_ALERT_PAUSED_TEXT),
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                    )
                }
            } else {
                micFgsGranted = false
                val notification = buildMonitorNotification(statusText ?: computeMonitorStatusText())
                ServiceCompat.startForeground(
                    this,
                    FGS_NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                )
            }
        } else {
            micFgsGranted = wantsMicFgs
            val notification = buildMonitorNotification(statusText ?: computeMonitorStatusText())
            ServiceCompat.startForeground(this, FGS_NOTIFICATION_ID, notification, 0)
        }
    }

    private fun syncVoiceTriggerFromConfig() {
        VoiceTriggerManager.getInstance(this).syncConfig(
            enabled = configStore.voiceTriggerEnabled,
            guardActive = configStore.isVoiceGuardActiveNow(),
            guardUntilMs = configStore.voiceGuardUntilMs,
            phrase = configStore.voiceTriggerPhrase,
            message1 = configStore.voiceTriggerMessage1,
            message2 = configStore.voiceTriggerMessage2,
            micFgsGranted = micFgsGranted
        )
    }

    private fun applyVoiceGuardStateOnMainThread() {
        if (!running.get() && !configStore.hasAuthenticatedSession()) return
        scheduleVoiceGuardExpiryOnMainThread()
        promoteToForeground()
        syncVoiceTriggerFromConfig()
        updateMonitorNotificationFromState()
    }

    private fun scheduleVoiceGuardExpiryOnMainThread() {
        cancelVoiceGuardExpiryOnMainThread()
        if (!configStore.voiceTriggerEnabled || !configStore.isVoiceGuardActiveNow()) {
            return
        }
        val delayMs = (configStore.voiceGuardUntilMs - System.currentTimeMillis())
            .coerceAtLeast(100L) + 250L
        val runnable = Runnable {
            guardExpiryRunnable = null
            applyVoiceGuardStateOnMainThread()
        }
        guardExpiryRunnable = runnable
        mainHandler.postDelayed(runnable, delayMs)
    }

    private fun cancelVoiceGuardExpiryOnMainThread() {
        guardExpiryRunnable?.let { mainHandler.removeCallbacks(it) }
        guardExpiryRunnable = null
    }

    private fun computeMonitorStatusText(): String {
        val hasMicPermission = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        val wantsMicFgs = configStore.voiceTriggerEnabled &&
            configStore.isVoiceGuardActiveNow() &&
            hasMicPermission
        val vtm = VoiceTriggerManager.getInstance(this)
        return when {
            wantsMicFgs && (!micFgsGranted || vtm.isMicSilenced()) -> VOICE_ALERT_PAUSED_TEXT
            micFgsGranted && vtm.isActivelyCapturing() -> VOICE_ALERT_ARMED_TEXT
            else -> baseMonitorStatusText
        }
    }

    private fun updateMonitorNotificationFromState() {
        try {
            notificationManager.notify(
                FGS_NOTIFICATION_ID,
                buildMonitorNotification(computeMonitorStatusText())
            )
        } catch (_: Exception) {
        }
    }

    private fun updateMonitorStatus(statusText: String) {
        baseMonitorStatusText = statusText
        updateMonitorNotificationFromState()
    }

    private fun ensureSseWorkerRunning() {
        if (running.compareAndSet(false, true)) {
            val worker = Thread({
                runSseLoop()
            }, "UserSseMonitor")
            worker.isDaemon = true
            sseWorkerThread = worker
            worker.start()
        } else {
            interruptCurrentCallAndWakeReconnect()
        }
    }

    private fun interruptCurrentCallAndWakeReconnect() {
        activeSseCall.getAndSet(null)?.cancel()
        synchronized(reconnectLock) {
            reconnectLock.notifyAll()
        }
    }

    private fun stopMonitorAndSelf() {
        running.set(false)
        configStore.sseConnected = false
        micFgsGranted = false
        mainHandler.post { cancelVoiceGuardExpiryOnMainThread() }
        VoiceTriggerManager.getInstance(this).shutdown()
        interruptCurrentCallAndWakeReconnect()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun runSseLoop() {
        val backoffStepsMs = longArrayOf(1_000L, 2_000L, 5_000L, 10_000L, 20_000L)
        var failureCount = 0

        while (running.get()) {
            val origin = configStore.serverOrigin
            val cookie = configStore.sessionCookieValue
            if (origin.isEmpty() || cookie.isEmpty()) {
                Log.i(TAG, "Session cleared; exiting SSE loop.")
                stopMonitorAndSelf()
                return
            }

            if (!syncAppConfigOnce(origin, cookie)) {
                if (!running.get()) return
                failureCount++
                val delay = backoffStepsMs[(failureCount - 1).coerceAtMost(backoffStepsMs.lastIndex)]
                waitForReconnectWindow(delay)
                continue
            }

            AlarmEngine.getInstance(this).flushPendingAcks()

            val reqBuilder = Request.Builder()
                .url("$origin/api/user/events")
                .header("Accept", "text/event-stream")
                .header("Cache-Control", "no-cache")
                .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")

            val cursor = configStore.lastEventId
            if (cursor >= 0L) {
                reqBuilder.header("Last-Event-ID", cursor.toString())
            }

            val call = sseClient.newCall(reqBuilder.build())
            activeSseCall.set(call)

            try {
                call.execute().use { response ->
                    val code = response.code
                    if (code == 401 || code == 403) {
                        Log.w(TAG, "SSE stream rejected with HTTP $code; revoking local session.")
                        handleAuthRevoked("User session expired or revoked (HTTP $code).")
                        return
                    }
                    if (!response.isSuccessful) {
                        throw IOException("SSE endpoint returned HTTP $code")
                    }

                    val body = response.body ?: throw IOException("SSE response body missing")
                    failureCount = 0
                    configStore.sseConnected = true
                    updateMonitorStatus("Live monitor active • Alerts armed")
                    broadcastBridgeStatus()

                    val parser = SseParser(configStore.lastEventId)
                    val source = body.source()
                    while (running.get() && !call.isCanceled()) {
                        val line = source.readUtf8Line() ?: break
                        val dispatched = parser.feedLine(line) ?: continue
                        if (parser.lastEventId >= 0L && parser.lastEventId != configStore.lastEventId) {
                            configStore.lastEventId = parser.lastEventId
                        }
                        when (dispatched) {
                            is SseDispatch.Message -> handleSseMessage(dispatched, origin, cookie)
                            is SseDispatch.KeepAliveComment -> {
                                // 15s server heartbeat verified socket liveness within 35s readTimeout
                            }
                            is SseDispatch.RetryHint -> {
                                // Server retry hint acknowledged
                            }
                        }
                    }
                }
            } catch (t: Throwable) {
                configStore.sseConnected = false
                broadcastBridgeStatus()
                if (!running.get()) break
                if (!call.isCanceled()) {
                    failureCount++
                    Log.w(TAG, "SSE stream disconnected (attempt $failureCount): ${t.message}")
                    updateMonitorStatus("Reconnecting to server event stream...")
                }
            } finally {
                activeSseCall.compareAndSet(call, null)
                configStore.sseConnected = false
            }

            if (!running.get()) break
            val waitMs = if (failureCount <= 0) {
                500L
            } else {
                backoffStepsMs[(failureCount - 1).coerceAtMost(backoffStepsMs.lastIndex)]
            }
            waitForReconnectWindow(waitMs)
        }
    }

    private fun handleSseMessage(
        message: SseDispatch.Message,
        origin: String,
        cookie: String
    ) {
        val actions = try {
            UserEventDecoder.decode(
                message = message,
                defaultNewBookingChimeCount = configStore.newBookingChimeCount
            )
        } catch (t: Throwable) {
            Log.e(TAG, "Malformed SSE event payload (id=${message.id}, event=${message.event})", t)
            return
        }

        for (action in actions) {
            when (action) {
                is ServerSseAction.Alert -> {
                    acquireBoundedWakeLock(ALERT_WAKE_LOCK_TIMEOUT_MS, "AssistantUI:SseAlert")
                    AlarmEngine.getInstance(this).handleEnvelope(action.envelope)
                    broadcastEventToWebView(action.envelope.eventType)
                }
                is ServerSseAction.UiReload -> {
                    if (!action.frontendBuildId.isNullOrBlank()) {
                        configStore.frontendBuildId = action.frontendBuildId
                    }
                    broadcastWebViewReload()
                }
                is ServerSseAction.ConfigUpdated -> {
                    syncAppConfigOnce(origin, cookie)
                    broadcastEventToWebView("config_updated")
                }
                ServerSseAction.CalendarRefresh -> {
                    broadcastEventToWebView("calendar_refresh")
                }
                is ServerSseAction.CallUpdated -> {
                    broadcastEventToWebView("call_updated")
                }
            }
        }
    }

    /**
     * Synchronizes `/api/user/app-config` into ConfigStore.
     * Returns true if successful, or false if transient failure / auth revoked.
     */
    private fun syncAppConfigOnce(origin: String, cookie: String): Boolean {
        val req = Request.Builder()
            .url("$origin/api/user/app-config")
            .header("Accept", "application/json")
            .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")
            .get()
            .build()

        return try {
            configHttpClient.newCall(req).execute().use { resp ->
                if (resp.code == 401 || resp.code == 403) {
                    handleAuthRevoked("User access rejected (HTTP ${resp.code}).")
                    return false
                }
                if (!resp.isSuccessful) {
                    Log.w(TAG, "GET /api/user/app-config returned HTTP ${resp.code}")
                    return false
                }
                val rawBody = resp.body?.string().orEmpty()
                if (rawBody.isBlank()) return false
                val json = JSONObject(rawBody)
                val syncResult = configStore.syncFromAppConfigJson(json)
                maybeNotifyAppUpdate()
                mainHandler.post {
                    if (running.get()) {
                        applyVoiceGuardStateOnMainThread()
                    }
                }
                if (syncResult.frontendBuildChanged) {
                    Log.i(
                        TAG,
                        "Detected frontend build update (${syncResult.previousBuildId} -> ${syncResult.currentBuildId}); triggering WebView reload"
                    )
                    broadcastWebViewReload()
                }
                true
            }
        } catch (t: Throwable) {
            Log.w(TAG, "Failed to sync /api/user/app-config: ${t.message}")
            false
        }
    }

    private fun handleAuthRevoked(reason: String) {
        running.set(false)
        configStore.clearSession()
        AlarmEngine.getInstance(this).silence("*")
        try {
            val cm = CookieManager.getInstance()
            cm.removeAllCookies(null)
            cm.flush()
        } catch (_: Exception) {
        }
        val intent = Intent(ACTION_AUTH_REVOKED).apply {
            setPackage(packageName)
            putExtra(EXTRA_REASON, reason)
        }
        sendBroadcast(intent)
        stopMonitorAndSelf()
    }

    private fun acquireBoundedWakeLock(timeoutMs: Long, tag: String) {
        try {
            val wl = powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, tag)
            wl.setReferenceCounted(false)
            wl.acquire(timeoutMs)
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to acquire bounded wake lock ($tag)", t)
        }
    }

    private fun waitForReconnectWindow(delayMs: Long) {
        synchronized(reconnectLock) {
            try {
                reconnectLock.wait(delayMs.coerceAtLeast(100L))
            } catch (_: InterruptedException) {
            }
        }
    }

    private fun broadcastWebViewReload() {
        val intent = Intent(ACTION_WEBVIEW_RELOAD).apply {
            setPackage(packageName)
        }
        sendBroadcast(intent)
    }

    private fun broadcastEventToWebView(eventType: String) {
        val intent = Intent(ACTION_SSE_BRIDGE_EVENT).apply {
            setPackage(packageName)
            putExtra(EXTRA_EVENT_TYPE, eventType)
        }
        sendBroadcast(intent)
    }

    private fun broadcastBridgeStatus() {
        broadcastEventToWebView("sse_status")
    }

    private fun buildMonitorNotification(statusText: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val pendingOpen = PendingIntent.getActivity(
            this,
            6101,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, FGS_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(statusText)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setContentIntent(pendingOpen)
            .build()
    }

    private fun maybeNotifyAppUpdate() {
        val installedVersionCode = try {
            val pkgInfo = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                packageManager.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(packageName, 0)
            }
            PackageInfoCompat.getLongVersionCode(pkgInfo)
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to read installed package versionCode", t)
            return
        }

        val info = configStore.getAvailableAppUpdate(installedVersionCode) ?: return
        if (info.versionCode <= configStore.lastNotifiedUpdateVersionCode) {
            return
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS
            ) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }

        ensureUpdateNotificationChannel()

        val launchIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra(MainActivity.EXTRA_TRIGGER_APP_UPDATE, true)
        }
        val pendingLaunch = PendingIntent.getActivity(
            this,
            UPDATE_PENDING_INTENT_REQUEST_CODE,
            launchIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notification = NotificationCompat.Builder(this, UPDATE_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle("App Update Available (v${info.versionName})")
            .setContentText("Tap to download and install the Assistant User update.")
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setAutoCancel(true)
            .setContentIntent(pendingLaunch)
            .build()

        notificationManager.notify(UPDATE_NOTIFICATION_ID, notification)
        configStore.lastNotifiedUpdateVersionCode = info.versionCode
    }

    private fun ensureUpdateNotificationChannel() {
        val channel = NotificationChannel(
            UPDATE_CHANNEL_ID,
            "App Updates",
            NotificationManager.IMPORTANCE_DEFAULT
        ).apply {
            description = "Notifies when a new Assistant User APK update is available"
            setSound(null, null)
            enableVibration(false)
        }
        notificationManager.createNotificationChannel(channel)
    }

    private fun ensureMonitorNotificationChannel() {
        val channel = NotificationChannel(
            FGS_CHANNEL_ID,
            getString(R.string.fgs_channel_name),
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = getString(R.string.fgs_channel_desc)
            setShowBadge(false)
        }
        notificationManager.createNotificationChannel(channel)
    }

    companion object {
        private const val TAG = "UserEventFGS"
        const val SSE_READ_TIMEOUT_MS = 35_000L
        private const val ALERT_WAKE_LOCK_TIMEOUT_MS = 10_000L

        const val FGS_CHANNEL_ID = "employee_live_monitor_v1"
        const val FGS_NOTIFICATION_ID = 4100
        const val UPDATE_CHANNEL_ID = "app_updates_v1"
        const val UPDATE_NOTIFICATION_ID = 4300
        private const val UPDATE_PENDING_INTENT_REQUEST_CODE = 6102
        private const val VOICE_ALERT_ARMED_TEXT = "Voice Alert ARMED"
        private const val VOICE_ALERT_PAUSED_TEXT = "Voice Alert PAUSED — tap to open app & arm"

        const val ACTION_START_OR_RECONNECT = "au.assistantui.employee.ACTION_START_OR_RECONNECT"
        const val ACTION_STOP_SERVICE = "au.assistantui.employee.ACTION_STOP_SERVICE"
        const val ACTION_ACK_ALERT = "au.assistantui.employee.ACTION_ACK_ALERT"
        const val ACTION_OFFLINE_SMS_ALERT = "au.assistantui.employee.ACTION_OFFLINE_SMS_ALERT"
        const val ACTION_CANCEL_VOICE_ALERT = "au.assistantui.employee.ACTION_CANCEL_VOICE_ALERT"
        const val ACTION_REFRESH_VOICE_TRIGGER = "au.assistantui.employee.ACTION_REFRESH_VOICE_TRIGGER"

        const val ACTION_WEBVIEW_RELOAD = "au.assistantui.employee.ACTION_WEBVIEW_RELOAD"
        const val ACTION_AUTH_REVOKED = "au.assistantui.employee.ACTION_AUTH_REVOKED"
        const val ACTION_SSE_BRIDGE_EVENT = "au.assistantui.employee.ACTION_SSE_BRIDGE_EVENT"

        const val EXTRA_REASON = "extra_reason"
        const val EXTRA_EVENT_TYPE = "extra_event_type"

        fun startOrReconnect(context: Context) {
            val intent = Intent(context, UserEventForegroundService::class.java).apply {
                action = ACTION_START_OR_RECONNECT
            }
            ContextCompat.startForegroundService(context, intent)
        }

        fun refreshVoiceTrigger(context: Context) {
            val intent = Intent(context, UserEventForegroundService::class.java).apply {
                action = ACTION_REFRESH_VOICE_TRIGGER
            }
            ContextCompat.startForegroundService(context, intent)
        }

        fun stop(context: Context) {
            val intent = Intent(context, UserEventForegroundService::class.java)
            context.stopService(intent)
        }
    }
}
