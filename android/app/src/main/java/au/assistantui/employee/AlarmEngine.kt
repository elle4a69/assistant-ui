package au.assistantui.employee

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Build
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.PI
import kotlin.math.sin

class AlarmEngine private constructor(context: Context) {

    private val appContext = context.applicationContext
    private val configStore = ConfigStore(appContext)
    private val audioManager = appContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val notificationManager =
        appContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    private val volumeTracker = VolumeOverrideTracker(
        persistence = configStore,
        streamController = object : AlarmStreamController {
            override fun getCurrentAlarmVolume(): Int =
                audioManager.getStreamVolume(AudioManager.STREAM_ALARM)

            override fun getMaxAlarmVolume(): Int =
                audioManager.getStreamMaxVolume(AudioManager.STREAM_ALARM)

            override fun setAlarmVolume(volume: Int) {
                audioManager.setStreamVolume(AudioManager.STREAM_ALARM, volume, 0)
            }
        }
    )

    private val ackHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(10, TimeUnit.SECONDS)
        .build()

    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val playbackLock = Any()
    private val playbackGeneration = AtomicInteger(0)
    private val currentlyPlaying = AtomicBoolean(false)

    @Volatile
    private var activeTrack: AudioTrack? = null

    @Volatile
    private var activeAlertId: String? = null

    @Volatile
    private var activeBehavior: AlertBehavior? = null

    init {
        ensureAlertNotificationChannel()
    }

    fun isPlaying(): Boolean = currentlyPlaying.get()

    /**
     * Startup crash recovery: if the process previously died while STREAM_ALARM was
     * forced to 100%, restores the user's pre-override volume and clears the sentinel.
     */
    fun recoverStaleVolumeIfNeeded() {
        val restored = volumeTracker.recoverStaleOverrideIfIdle(currentlyPlaying.get())
        if (restored) {
            Log.i(TAG, "Recovered pre-override STREAM_ALARM volume from persisted state.")
        }
    }

    fun handleEnvelope(envelope: DeclarativeAlertEnvelope) {
        when (envelope.behavior) {
            AlertBehavior.SILENCE -> {
                silence(envelope.targetAlertId ?: envelope.alertId)
            }
            AlertBehavior.BURST -> {
                startPlayback(envelope)
            }
            AlertBehavior.CONTINUOUS_UNTIL_ACK -> {
                startPlayback(envelope)
            }
        }
    }

    fun triggerTestAlarm() {
        val testEnvelope = DeclarativeAlertEnvelope(
            alertId = "test_alarm:${System.currentTimeMillis()}",
            eventType = "test_alarm",
            category = "test_alarm",
            behavior = AlertBehavior.BURST,
            burstCount = 2,
            forceMaxAlarmVolume = true,
            title = "100% Volume Hardware Alarm Test",
            bodyLines = listOf(
                "Speaker routing and volume override verified.",
                "Alarm volume restores automatically when chimes finish."
            ),
            deepLinkPath = "/bookings"
        )
        handleEnvelope(testEnvelope)
    }

    /**
     * Stops alarm playback, restores STREAM_ALARM volume, dismisses lockscreen UI,
     * and optionally POSTs the server's declarative ackEndpoint.
     */
    fun acknowledgeAlert(
        envelope: DeclarativeAlertEnvelope? = configStore.activeAlertEnvelope,
        postAckEndpoint: Boolean = true
    ) {
        stopPlaybackInternal(cancelNotification = true, dismissFullScreenUi = true)
        if (postAckEndpoint && envelope != null && !envelope.ackEndpoint.isNullOrBlank()) {
            dispatchAckPost(envelope.ackEndpoint)
        }
    }

    /**
     * Silences active alarm if targetAlertId is null/"*" or matches the currently playing alert.
     */
    fun silence(targetAlertId: String?) {
        synchronized(playbackLock) {
            val currentId = activeAlertId ?: configStore.activeAlertEnvelope?.alertId
            val matches = targetAlertId.isNullOrBlank() ||
                targetAlertId == "*" ||
                targetAlertId == "silence" ||
                currentId == null ||
                currentId == targetAlertId
            if (!matches) {
                return
            }
        }
        stopPlaybackInternal(cancelNotification = true, dismissFullScreenUi = true)
    }

    /**
     * Synchronously stops any ringing alarm and restores STREAM_ALARM before WebRTC
     * voice communication claims MODE_IN_COMMUNICATION audio focus.
     */
    fun stopAndRestoreForVoiceCall() {
        stopPlaybackInternal(cancelNotification = true, dismissFullScreenUi = true)
    }

    private fun startPlayback(envelope: DeclarativeAlertEnvelope) {
        ensureAlertNotificationChannel()
        val gen = playbackGeneration.incrementAndGet()

        synchronized(playbackLock) {
            stopAudioAndVibrationLocked()
            activeAlertId = envelope.alertId
            activeBehavior = envelope.behavior
            configStore.activeAlertEnvelope = envelope
            currentlyPlaying.set(true)

            if (envelope.forceMaxAlarmVolume) {
                when (val res = volumeTracker.engageMaxVolume()) {
                    is VolumeEngageResult.Overridden -> {
                        Log.i(
                            TAG,
                            "STREAM_ALARM overridden from ${res.savedVolume} to ${res.appliedMaxVolume} for ${envelope.alertId}"
                        )
                    }
                    is VolumeEngageResult.BlockedByDndPolicy -> {
                        Log.w(TAG, "STREAM_ALARM override blocked by DND policy: ${res.message}")
                    }
                    VolumeEngageResult.Unavailable -> {
                        Log.w(TAG, "STREAM_ALARM max volume unavailable on device.")
                    }
                }
            }
        }

        postAlertNotification(envelope)
        startVibration(envelope.behavior == AlertBehavior.CONTINUOUS_UNTIL_ACK)

        val playThread = Thread({
            runPcmPlaybackLoop(envelope, gen)
        }, "EmployeeAlarmPcm-$gen")
        playThread.isDaemon = true
        playThread.priority = Thread.MAX_PRIORITY
        playThread.start()
    }

    private fun runPcmPlaybackLoop(envelope: DeclarativeAlertEnvelope, generation: Int) {
        val sampleRate = SAMPLE_RATE_HZ
        val cyclePcm = if (envelope.behavior == AlertBehavior.BURST) {
            synthesizeBurstChimePcm(sampleRate)
        } else {
            synthesizeContinuousSirenPcm(sampleRate, envelope.category)
        }

        val minBufBytes = AudioTrack.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(sampleRate * 2 / 4)

        val audioAttributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build()

        val format = AudioFormat.Builder()
            .setSampleRate(sampleRate)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
            .build()

        var track: AudioTrack? = null
        try {
            track = AudioTrack.Builder()
                .setAudioAttributes(audioAttributes)
                .setAudioFormat(format)
                .setBufferSizeInBytes(minBufBytes)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build()

            routeToBuiltinSpeakerIfAvailable(track)

            synchronized(playbackLock) {
                if (playbackGeneration.get() != generation) {
                    track.release()
                    return
                }
                activeTrack = track
            }

            track.play()

            val chunkSamples = 2048
            val maxDurationMs = envelope.maxDurationMs?.takeIf { it > 0L }
            val startedAtMs = System.currentTimeMillis()
            if (envelope.behavior == AlertBehavior.BURST) {
                val repeats = envelope.burstCount.coerceIn(1, 10)
                for (iteration in 0 until repeats) {
                    if (playbackGeneration.get() != generation) break
                    if (maxDurationMs != null && System.currentTimeMillis() - startedAtMs >= maxDurationMs) break
                    writeSamplesInterruptibly(track, cyclePcm, chunkSamples, generation, startedAtMs, maxDurationMs)
                }
            } else {
                while (playbackGeneration.get() == generation) {
                    if (maxDurationMs != null && System.currentTimeMillis() - startedAtMs >= maxDurationMs) break
                    writeSamplesInterruptibly(track, cyclePcm, chunkSamples, generation, startedAtMs, maxDurationMs)
                }
            }
        } catch (t: Throwable) {
            Log.e(TAG, "Hardware AudioTrack alarm playback error for ${envelope.alertId}", t)
        } finally {
            try {
                track?.pause()
                track?.flush()
                track?.release()
            } catch (_: Exception) {
            }

            var completedNaturally = false
            synchronized(playbackLock) {
                if (activeTrack === track) {
                    activeTrack = null
                }
                if (playbackGeneration.get() == generation) {
                    completedNaturally = true
                    currentlyPlaying.set(false)
                    activeAlertId = null
                    activeBehavior = null
                    if (envelope.behavior == AlertBehavior.BURST) {
                        configStore.activeAlertEnvelope = null
                    }
                    cancelVibration()
                    volumeTracker.restoreVolumeIfOverridden()
                }
            }
            if (completedNaturally && envelope.category == "test_alarm") {
                NotificationManagerCompat.from(appContext).cancel(ALERT_NOTIFICATION_ID)
            }
        }
    }

    private fun writeSamplesInterruptibly(
        track: AudioTrack,
        samples: ShortArray,
        chunkSamples: Int,
        generation: Int,
        startedAtMs: Long,
        maxDurationMs: Long?
    ) {
        var offset = 0
        while (offset < samples.size && playbackGeneration.get() == generation) {
            if (maxDurationMs != null && System.currentTimeMillis() - startedAtMs >= maxDurationMs) break
            val count = minOf(chunkSamples, samples.size - offset)
            val written = track.write(samples, offset, count)
            if (written <= 0) break
            offset += written
        }
    }

    private fun routeToBuiltinSpeakerIfAvailable(track: AudioTrack) {
        try {
            val outputs = audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
            val builtinSpeaker = outputs.firstOrNull {
                it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
            }
            if (builtinSpeaker != null) {
                track.preferredDevice = builtinSpeaker
            }
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to set preferred builtin speaker device", t)
        }
    }

    private fun stopPlaybackInternal(cancelNotification: Boolean, dismissFullScreenUi: Boolean) {
        synchronized(playbackLock) {
            playbackGeneration.incrementAndGet()
            currentlyPlaying.set(false)
            activeAlertId = null
            activeBehavior = null
            configStore.activeAlertEnvelope = null
            stopAudioAndVibrationLocked()
            volumeTracker.restoreVolumeIfOverridden()
        }

        if (cancelNotification) {
            NotificationManagerCompat.from(appContext).cancel(ALERT_NOTIFICATION_ID)
        }
        if (dismissFullScreenUi) {
            val dismissIntent = Intent(ACTION_DISMISS_ALERT_UI).apply {
                setPackage(appContext.packageName)
            }
            appContext.sendBroadcast(dismissIntent)
        }
    }

    private fun stopAudioAndVibrationLocked() {
        val track = activeTrack
        activeTrack = null
        if (track != null) {
            try {
                track.pause()
                track.flush()
            } catch (_: Exception) {
            }
        }
        cancelVibration()
    }

    private fun startVibration(continuous: Boolean) {
        val vibrator = resolveVibrator() ?: return
        if (!vibrator.hasVibrator()) return
        val pattern = if (continuous) {
            longArrayOf(0L, 450L, 250L, 450L, 600L)
        } else {
            longArrayOf(0L, 260L, 140L, 260L)
        }
        val repeatIndex = if (continuous) 0 else -1
        try {
            val effect = VibrationEffect.createWaveform(pattern, repeatIndex)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                val attrs = VibrationAttributes.Builder()
                    .setUsage(VibrationAttributes.USAGE_ALARM)
                    .build()
                vibrator.vibrate(effect, attrs)
            } else {
                @Suppress("DEPRECATION")
                val audioAttrs = AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
                @Suppress("DEPRECATION")
                vibrator.vibrate(effect, audioAttrs)
            }
        } catch (t: Throwable) {
            Log.w(TAG, "Vibration start failed", t)
        }
    }

    private fun cancelVibration() {
        try {
            resolveVibrator()?.cancel()
        } catch (_: Exception) {
        }
    }

    private fun resolveVibrator(): Vibrator? {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val vm = appContext.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
            vm?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            appContext.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        }
    }

    private fun postAlertNotification(envelope: DeclarativeAlertEnvelope) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                appContext,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                Log.w(TAG, "POST_NOTIFICATIONS not granted; audio alarm playing without visual banner.")
                return
            }
        }

        val envelopeJson = envelope.toJsonString()
        val requiresMessage = envelope.alertMode == "require_message" || !envelope.allowAck

        val fullScreenIntent = Intent(appContext, FullScreenAlertActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_SINGLE_TOP or
                Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(EXTRA_ENVELOPE_JSON, envelopeJson)
        }
        val fullScreenPendingIntent = PendingIntent.getActivity(
            appContext,
            REQUEST_CODE_FULL_SCREEN,
            fullScreenIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val openMainIntent = Intent(appContext, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_SINGLE_TOP or
                Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(MainActivity.EXTRA_DEEP_LINK_PATH, envelope.deepLinkPath)
            if (!requiresMessage) {
                putExtra(MainActivity.EXTRA_ACK_ENVELOPE_JSON, envelopeJson)
            }
        }
        val openMainPendingIntent = PendingIntent.getActivity(
            appContext,
            REQUEST_CODE_OPEN_MAIN,
            openMainIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val ackServiceIntent = Intent(appContext, EmployeeEventForegroundService::class.java).apply {
            action = EmployeeEventForegroundService.ACTION_ACK_ALERT
            putExtra(EXTRA_ENVELOPE_JSON, envelopeJson)
        }
        val ackPendingIntent = PendingIntent.getService(
            appContext,
            REQUEST_CODE_ACK_SERVICE,
            ackServiceIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val summaryText = envelope.bodyLines.joinToString(" • ").ifBlank {
            "Tap to open ${envelope.deepLinkPath}"
        }
        val inboxStyle = NotificationCompat.InboxStyle().setBigContentTitle(envelope.title)
        envelope.bodyLines.forEach { inboxStyle.addLine(it) }

        val category = if (envelope.category == "incoming_call") {
            NotificationCompat.CATEGORY_CALL
        } else {
            NotificationCompat.CATEGORY_ALARM
        }

        val primaryActionLabel = when {
            requiresMessage -> "Open & Message Client"
            envelope.category == "incoming_call" -> "Answer / Open"
            envelope.category == "booking_end_warning" -> "OK"
            else -> "Acknowledge & Open"
        }

        val builder = NotificationCompat.Builder(appContext, ALERT_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle(envelope.title)
            .setContentText(summaryText)
            .setStyle(inboxStyle)
            .setCategory(category)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(envelope.behavior != AlertBehavior.CONTINUOUS_UNTIL_ACK)
            .setOngoing(envelope.behavior == AlertBehavior.CONTINUOUS_UNTIL_ACK)
            .setContentIntent(openMainPendingIntent)
            .addAction(R.drawable.ic_stat_alarm, primaryActionLabel, openMainPendingIntent)

        if (envelope.behavior == AlertBehavior.CONTINUOUS_UNTIL_ACK) {
            if (!requiresMessage) {
                val silenceLabel = if (envelope.category == "booking_end_warning") "OK" else "Silence & Ack"
                builder.addAction(R.drawable.ic_stat_alarm, silenceLabel, ackPendingIntent)
            }
            builder.setFullScreenIntent(fullScreenPendingIntent, true)
        } else if (envelope.category != "test_alarm") {
            builder.setFullScreenIntent(fullScreenPendingIntent, true)
        }

        NotificationManagerCompat.from(appContext).notify(ALERT_NOTIFICATION_ID, builder.build())
    }

    private fun dispatchAckPost(ackEndpoint: String) {
        val origin = configStore.serverOrigin
        val sessionCookie = configStore.sessionCookieValue
        if (origin.isEmpty() || sessionCookie.isEmpty() || !ackEndpoint.startsWith("/")) {
            Log.w(TAG, "Cannot dispatch ackEndpoint=$ackEndpoint: missing authenticated session.")
            return
        }

        ioExecutor.execute {
            val url = "$origin$ackEndpoint"
            val req = Request.Builder()
                .url(url)
                .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$sessionCookie")
                .post("{}".toRequestBody("application/json; charset=utf-8".toMediaType()))
                .build()
            try {
                ackHttpClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        Log.e(TAG, "ackEndpoint POST $ackEndpoint failed with HTTP ${resp.code}")
                    } else {
                        Log.i(TAG, "ackEndpoint POST $ackEndpoint succeeded (${resp.code})")
                    }
                }
            } catch (t: Throwable) {
                Log.e(TAG, "ackEndpoint POST $ackEndpoint network error", t)
            }
        }
    }

    private fun ensureAlertNotificationChannel() {
        val channel = NotificationChannel(
            ALERT_CHANNEL_ID,
            appContext.getString(R.string.alert_channel_name),
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = appContext.getString(R.string.alert_channel_desc)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            setBypassDnd(true)
            setSound(null, null)
            enableVibration(false)
        }
        notificationManager.createNotificationChannel(channel)
    }

    private fun synthesizeBurstChimePcm(sampleRate: Int): ShortArray {
        val notes = listOf(
            ToneSegment(freqHz = 880.0, durationMs = 130, amplitude = 0.85),
            ToneSegment(freqHz = 1174.66, durationMs = 130, amplitude = 0.88),
            ToneSegment(freqHz = 1318.51, durationMs = 210, amplitude = 0.92),
            ToneSegment(freqHz = 0.0, durationMs = 190, amplitude = 0.0)
        )
        return renderSegments(sampleRate, notes)
    }

    private fun synthesizeContinuousSirenPcm(sampleRate: Int, category: String): ShortArray {
        val segments = if (category == "incoming_call" || category == "booking_end_warning") {
            listOf(
                ToneSegment(freqHz = 783.99, secondaryFreqHz = 987.77, durationMs = 380, amplitude = 0.90),
                ToneSegment(freqHz = 0.0, durationMs = 160, amplitude = 0.0),
                ToneSegment(freqHz = 783.99, secondaryFreqHz = 987.77, durationMs = 380, amplitude = 0.90),
                ToneSegment(freqHz = 0.0, durationMs = 680, amplitude = 0.0)
            )
        } else {
            listOf(
                ToneSegment(freqHz = 987.77, durationMs = 220, amplitude = 0.92),
                ToneSegment(freqHz = 1318.51, durationMs = 220, amplitude = 0.94),
                ToneSegment(freqHz = 1567.98, durationMs = 240, amplitude = 0.95),
                ToneSegment(freqHz = 0.0, durationMs = 160, amplitude = 0.0)
            )
        }
        return renderSegments(sampleRate, segments)
    }

    private data class ToneSegment(
        val freqHz: Double,
        val secondaryFreqHz: Double = 0.0,
        val durationMs: Int,
        val amplitude: Double
    )

    private fun renderSegments(sampleRate: Int, segments: List<ToneSegment>): ShortArray {
        val totalSamples = segments.sumOf { (sampleRate * it.durationMs) / 1000 }
        val buffer = ShortArray(totalSamples)
        var cursor = 0
        val fadeSamples = (sampleRate * 8) / 1000 // 8ms de-click envelope

        for (seg in segments) {
            val segSamples = (sampleRate * seg.durationMs) / 1000
            if (seg.freqHz <= 0.0 || seg.amplitude <= 0.0) {
                cursor += segSamples
                continue
            }
            for (i in 0 until segSamples) {
                val t = i.toDouble() / sampleRate.toDouble()
                val primary = sin(2.0 * PI * seg.freqHz * t)
                val wave = if (seg.secondaryFreqHz > 0.0) {
                    0.55 * primary + 0.45 * sin(2.0 * PI * seg.secondaryFreqHz * t)
                } else {
                    0.82 * primary + 0.18 * sin(4.0 * PI * seg.freqHz * t)
                }
                val env = when {
                    i < fadeSamples -> i.toDouble() / fadeSamples.toDouble()
                    i > segSamples - fadeSamples -> (segSamples - i).toDouble() / fadeSamples.toDouble()
                    else -> 1.0
                }.coerceIn(0.0, 1.0)

                val sampleVal = (wave * seg.amplitude * env * Short.MAX_VALUE.toDouble())
                    .toInt()
                    .coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
                buffer[cursor + i] = sampleVal.toShort()
            }
            cursor += segSamples
        }
        return buffer
    }

    companion object {
        private const val TAG = "AlarmEngine"
        private const val SAMPLE_RATE_HZ = 44100
        const val ALERT_CHANNEL_ID = "employee_critical_alarms_v1"
        const val ALERT_NOTIFICATION_ID = 4201
        const val EXTRA_ENVELOPE_JSON = "extra_declarative_envelope_json"
        const val ACTION_DISMISS_ALERT_UI = "au.assistantui.employee.ACTION_DISMISS_ALERT_UI"

        private const val REQUEST_CODE_FULL_SCREEN = 5101
        private const val REQUEST_CODE_OPEN_MAIN = 5102
        private const val REQUEST_CODE_ACK_SERVICE = 5103

        @Volatile
        private var instance: AlarmEngine? = null

        fun getInstance(context: Context): AlarmEngine {
            return instance ?: synchronized(this) {
                instance ?: AlarmEngine(context.applicationContext).also { instance = it }
            }
        }
    }
}
