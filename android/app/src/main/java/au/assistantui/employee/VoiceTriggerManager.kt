package au.assistantui.employee

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import org.vosk.android.StorageService
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

class VoiceTriggerManager private constructor(context: Context) {

    private val appContext = context.applicationContext
    private val powerManager = appContext.getSystemService(Context.POWER_SERVICE) as PowerManager
    private val notificationManager =
        appContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    private val scheduler = Executors.newSingleThreadScheduledExecutor { runnable ->
        Thread(runnable, "VoiceTriggerScheduler").apply { isDaemon = true }
    }

    private val stateLock = Any()
    private val stateGeneration = AtomicInteger(0)
    private val capturing = AtomicBoolean(false)

    @Volatile
    private var enabled = false

    @Volatile
    private var triggerPhrase = ConfigStore.DEFAULT_VOICE_TRIGGER_PHRASE

    @Volatile
    private var message1 = ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_1

    @Volatile
    private var message2 = ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_2

    @Volatile
    private var pausedForCall = false

    @Volatile
    private var countdownActive = false

    @Volatile
    private var sequenceActive = false

    @Volatile
    private var inCooldown = false

    @Volatile
    private var model: Model? = null

    @Volatile
    private var modelLoading = false

    private var captureThread: Thread? = null
    private var activeAudioRecord: AudioRecord? = null
    private var countdownFuture: ScheduledFuture<*>? = null
    private var cooldownFuture: ScheduledFuture<*>? = null
    private var activeWakeLock: PowerManager.WakeLock? = null

    init {
        ensureCountdownNotificationChannel()
    }

    fun syncConfig(enabled: Boolean, phrase: String, msg1: String, msg2: String) {
        synchronized(stateLock) {
            this.enabled = enabled
            this.triggerPhrase = phrase.trim().ifEmpty { ConfigStore.DEFAULT_VOICE_TRIGGER_PHRASE }
            this.message1 = msg1.trim().ifEmpty { ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_1 }
            this.message2 = msg2.trim().ifEmpty { ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_2 }

            if (!enabled) {
                cancelCountdownLocked(enterCooldown = false)
                stopCaptureLocked()
                return
            }

            if (model == null && !modelLoading) {
                loadVoskModelLocked()
            } else {
                evaluateCaptureStateLocked()
            }
        }
    }

    fun pauseForCall() {
        synchronized(stateLock) {
            pausedForCall = true
            stopCaptureLocked()
        }
    }

    fun resumeAfterCall() {
        synchronized(stateLock) {
            pausedForCall = false
            evaluateCaptureStateLocked()
        }
    }

    fun cancelCountdown() {
        synchronized(stateLock) {
            if (!countdownActive && !sequenceActive) {
                dismissCountdownNotification()
                return
            }
            val wasCountdown = countdownActive
            cancelCountdownLocked(enterCooldown = wasCountdown)
        }
    }

    fun shutdown() {
        synchronized(stateLock) {
            enabled = false
            cancelCountdownLocked(enterCooldown = false)
            stopCaptureLocked()
        }
    }

    private fun loadVoskModelLocked() {
        modelLoading = true
        StorageService.unpack(
            appContext,
            MODEL_ASSET_NAME,
            MODEL_TARGET_DIR,
            { loadedModel ->
                synchronized(stateLock) {
                    model = loadedModel
                    modelLoading = false
                    Log.i(TAG, "Vosk offline model loaded successfully")
                    evaluateCaptureStateLocked()
                }
            },
            { exception ->
                synchronized(stateLock) {
                    modelLoading = false
                }
                Log.e(TAG, "Failed to unpack Vosk offline model", exception)
            }
        )
    }

    private fun evaluateCaptureStateLocked() {
        val hasMicPerm = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED

        val shouldCapture = enabled &&
            hasMicPerm &&
            model != null &&
            !pausedForCall &&
            !countdownActive &&
            !sequenceActive &&
            !inCooldown

        if (shouldCapture) {
            startCaptureLocked()
        } else {
            stopCaptureLocked()
        }
    }

    private fun startCaptureLocked() {
        if (capturing.get()) return
        val activeModel = model ?: return

        capturing.set(true)
        val thread = Thread({
            runAudioCaptureLoop(activeModel)
        }, "VoskVoiceTrigger")
        thread.isDaemon = true
        captureThread = thread
        thread.start()
    }

    private fun stopCaptureLocked() {
        capturing.set(false)
        val record = activeAudioRecord
        activeAudioRecord = null
        if (record != null) {
            try {
                if (record.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    record.stop()
                }
            } catch (_: Exception) {
            }
            try {
                record.release()
            } catch (_: Exception) {
            }
        }
        captureThread?.interrupt()
        captureThread = null
    }

    private fun runAudioCaptureLoop(activeModel: Model) {
        val minBufBytes = AudioRecord.getMinBufferSize(
            SAMPLE_RATE_HZ,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(SAMPLE_RATE_HZ / 2)

        var record: AudioRecord? = null
        var recognizer: Recognizer? = null

        try {
            if (ContextCompat.checkSelfPermission(
                    appContext,
                    Manifest.permission.RECORD_AUDIO
                ) != PackageManager.PERMISSION_GRANTED
            ) {
                return
            }

            record = AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                SAMPLE_RATE_HZ,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                minBufBytes
            )
            if (record.state != AudioRecord.STATE_INITIALIZED) {
                Log.e(TAG, "AudioRecord failed to initialize for voice trigger")
                return
            }

            synchronized(stateLock) {
                if (!capturing.get()) {
                    record.release()
                    return
                }
                activeAudioRecord = record
            }

            recognizer = Recognizer(activeModel, SAMPLE_RATE_HZ.toFloat())
            record.startRecording()
            Log.i(TAG, "Offline Vosk voice trigger listening started")

            val buffer = ShortArray(READ_CHUNK_SAMPLES)
            while (capturing.get() && !Thread.currentThread().isInterrupted) {
                val read = record.read(buffer, 0, buffer.size)
                if (read < 0) {
                    Log.w(TAG, "AudioRecord read error code=$read")
                    break
                }
                if (read == 0) continue

                val isFinal = recognizer.acceptWaveForm(buffer, read)
                val transcriptJson = if (isFinal) {
                    recognizer.result
                } else {
                    recognizer.partialResult
                }

                if (matchesTriggerPhrase(transcriptJson, triggerPhrase)) {
                    Log.w(TAG, "Voice trigger phrase detected; arming 30s deterrence countdown")
                    onTriggerDetected()
                    break
                }
            }
        } catch (t: Throwable) {
            if (capturing.get()) {
                Log.e(TAG, "Vosk voice trigger capture loop error", t)
            }
        } finally {
            try {
                recognizer?.close()
            } catch (_: Exception) {
            }
            synchronized(stateLock) {
                if (activeAudioRecord === record) {
                    activeAudioRecord = null
                }
                capturing.set(false)
            }
            try {
                if (record?.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    record.stop()
                }
            } catch (_: Exception) {
            }
            try {
                record?.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun onTriggerDetected() {
        synchronized(stateLock) {
            if (!enabled || pausedForCall || countdownActive || sequenceActive) {
                return
            }
            countdownActive = true
            stopCaptureLocked()
            acquireCountdownWakeLockLocked()
            postCountdownNotification()

            val gen = stateGeneration.incrementAndGet()
            countdownFuture?.cancel(false)
            countdownFuture = scheduler.schedule({
                onCountdownElapsed(gen)
            }, COUNTDOWN_SECONDS, TimeUnit.SECONDS)
        }
    }

    private fun onCountdownElapsed(expectedGen: Int) {
        val msg1Snapshot: String
        val msg2Snapshot: String
        synchronized(stateLock) {
            if (stateGeneration.get() != expectedGen || !countdownActive || !enabled) {
                return
            }
            countdownActive = false
            sequenceActive = true
            countdownFuture = null
            msg1Snapshot = message1
            msg2Snapshot = message2
        }

        dismissCountdownNotification()

        AlarmEngine.getInstance(appContext).triggerVoiceDeterrenceSequence(
            message1 = msg1Snapshot,
            message2 = msg2Snapshot,
            onComplete = {
                resumeAfterCooldown()
            }
        )
    }

    private fun resumeAfterCooldown() {
        synchronized(stateLock) {
            sequenceActive = false
            releaseWakeLockLocked()
            if (!enabled) {
                inCooldown = false
                return
            }
            scheduleCooldownLocked(stateGeneration.get())
        }
    }

    private fun cancelCountdownLocked(enterCooldown: Boolean) {
        val gen = stateGeneration.incrementAndGet()
        countdownFuture?.cancel(false)
        countdownFuture = null
        countdownActive = false
        dismissCountdownNotification()
        releaseWakeLockLocked()

        if (enterCooldown && enabled) {
            scheduleCooldownLocked(gen)
        } else {
            cooldownFuture?.cancel(false)
            cooldownFuture = null
            inCooldown = false
            evaluateCaptureStateLocked()
        }
    }

    private fun scheduleCooldownLocked(gen: Int) {
        inCooldown = true
        cooldownFuture?.cancel(false)
        cooldownFuture = scheduler.schedule({
            synchronized(stateLock) {
                if (stateGeneration.get() == gen) {
                    inCooldown = false
                    cooldownFuture = null
                    evaluateCaptureStateLocked()
                }
            }
        }, COOLDOWN_SECONDS, TimeUnit.SECONDS)
    }

    private fun acquireCountdownWakeLockLocked() {
        releaseWakeLockLocked()
        try {
            val wl = powerManager.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "AssistantUI:VoiceTriggerDeterrence"
            )
            wl.setReferenceCounted(false)
            wl.acquire(WAKE_LOCK_TIMEOUT_MS)
            activeWakeLock = wl
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to acquire VoiceTrigger wake lock", t)
        }
    }

    private fun releaseWakeLockLocked() {
        val wl = activeWakeLock
        activeWakeLock = null
        if (wl != null && wl.isHeld) {
            try {
                wl.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun postCountdownNotification() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                appContext,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) return
        }

        val cancelIntent = Intent(appContext, EmployeeEventForegroundService::class.java).apply {
            action = EmployeeEventForegroundService.ACTION_CANCEL_VOICE_ALERT
        }
        val cancelPendingIntent = PendingIntent.getService(
            appContext,
            REQUEST_CODE_CANCEL_VOICE_ALERT,
            cancelIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notification = NotificationCompat.Builder(appContext, COUNTDOWN_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle("Voice Alert Armed (30s)")
            .setContentText("Deterrence alarm will sound in 30 seconds unless cancelled.")
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .addAction(R.drawable.ic_stat_alarm, "Cancel Alert", cancelPendingIntent)
            .build()

        NotificationManagerCompat.from(appContext).notify(COUNTDOWN_NOTIFICATION_ID, notification)
    }

    private fun dismissCountdownNotification() {
        NotificationManagerCompat.from(appContext).cancel(COUNTDOWN_NOTIFICATION_ID)
    }

    private fun ensureCountdownNotificationChannel() {
        val channel = NotificationChannel(
            COUNTDOWN_CHANNEL_ID,
            "Voice Alert Countdown",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "Discreet 30-second countdown before voice-activated deterrence alarm"
            setShowBadge(false)
            setSound(null, null)
            enableVibration(false)
        }
        notificationManager.createNotificationChannel(channel)
    }

    companion object {
        private const val TAG = "VoiceTriggerManager"
        private const val MODEL_ASSET_NAME = "model-en-us"
        private const val MODEL_TARGET_DIR = "model"
        private const val SAMPLE_RATE_HZ = 16000
        private const val READ_CHUNK_SAMPLES = 1600 // 100ms at 16kHz
        private const val COUNTDOWN_SECONDS = 30L
        private const val COOLDOWN_SECONDS = 10L
        private const val WAKE_LOCK_TIMEOUT_MS = 55_000L

        const val COUNTDOWN_CHANNEL_ID = "employee_voice_trigger_countdown_v1"
        const val COUNTDOWN_NOTIFICATION_ID = 4202
        private const val REQUEST_CODE_CANCEL_VOICE_ALERT = 5104

        private val PUNCTUATION_REGEX = Regex("[^a-z0-9\\s]")
        private val WHITESPACE_REGEX = Regex("\\s+")

        @Volatile
        private var instance: VoiceTriggerManager? = null

        fun getInstance(context: Context): VoiceTriggerManager {
            return instance ?: synchronized(this) {
                instance ?: VoiceTriggerManager(context.applicationContext).also { instance = it }
            }
        }

        fun matchesTriggerPhrase(transcriptJsonOrText: String, phrase: String): Boolean {
            val normalizedPhrase = normalizeForMatch(phrase)
            if (normalizedPhrase.isEmpty()) return false

            val rawTranscript = extractTranscriptText(transcriptJsonOrText)
            val normalizedTranscript = normalizeForMatch(rawTranscript)
            if (normalizedTranscript.isEmpty()) return false

            return " $normalizedTranscript ".contains(" $normalizedPhrase ")
        }

        private fun extractTranscriptText(transcriptJsonOrText: String): String {
            val trimmed = transcriptJsonOrText.trim()
            if (!trimmed.startsWith("{")) {
                return trimmed
            }
            return try {
                val obj = JSONObject(trimmed)
                when {
                    obj.has("text") -> obj.optString("text", "")
                    obj.has("partial") -> obj.optString("partial", "")
                    else -> trimmed
                }
            } catch (_: Exception) {
                trimmed
            }
        }

        private fun normalizeForMatch(input: String): String {
            return input
                .lowercase(Locale.ROOT)
                .replace(PUNCTUATION_REGEX, " ")
                .replace(WHITESPACE_REGEX, " ")
                .trim()
        }
    }
}
