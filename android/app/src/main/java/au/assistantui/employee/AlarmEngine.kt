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
import android.os.Bundle
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

internal data class VoiceCandidate(
    val name: String,
    val locale: Locale?,
    val isNetworkConnectionRequired: Boolean,
    val features: Set<String>?
)

private val KNOWN_MALE_VOICE_IDS = setOf(
    "en-au-x-aub",
    "en-au-x-aud",
    "en-us-x-tpd",
    "en-us-x-iom",
    "en-us-x-iol",
    "en-gb-x-gbb",
    "en-gb-x-gbd"
)

private val KNOWN_FEMALE_VOICE_IDS = setOf(
    "en-au-x-aua",
    "en-au-x-auc",
    "en-us-x-tpf",
    "en-us-x-sfg",
    "en-us-x-iog",
    "en-gb-x-gba",
    "en-gb-x-gbc"
)

internal fun selectStrongMaleVoiceName(
    candidates: Collection<VoiceCandidate>?,
    preferredLocale: Locale = Locale.getDefault()
): String? {
    if (candidates.isNullOrEmpty()) return null

    val englishCandidates = candidates.filter {
        it.locale?.language?.equals("en", ignoreCase = true) == true
    }
    if (englishCandidates.isEmpty()) return null

    val preferredCountry = preferredLocale.country

    var bestName: String? = null
    var bestScore = Int.MIN_VALUE

    for (candidate in englishCandidates) {
        val lowerName = candidate.name.lowercase(Locale.US)
        val features = candidate.features.orEmpty()
        val hasFemaleFeature = features.any { it.equals("gender=female", ignoreCase = true) }
        val hasMaleFeature = features.any { it.equals("gender=male", ignoreCase = true) }

        val isFemale = KNOWN_FEMALE_VOICE_IDS.any { lowerName.contains(it) } ||
            lowerName.contains("female") ||
            lowerName.contains("woman") ||
            lowerName.contains("_f_") ||
            hasFemaleFeature

        if (isFemale) {
            continue
        }

        val isMale = KNOWN_MALE_VOICE_IDS.any { lowerName.contains(it) } ||
            hasMaleFeature ||
            lowerName.contains("male") ||
            lowerName.contains("_m_") ||
            lowerName.contains("man")

        var score = 0
        if (isMale) score += 100
        if (!candidate.isNetworkConnectionRequired) score += 50

        val candidateCountry = candidate.locale?.country.orEmpty()
        if (preferredCountry.isNotEmpty() && candidateCountry.equals(preferredCountry, ignoreCase = true)) {
            score += 20
        }
        if (candidateCountry.equals("AU", ignoreCase = true)) {
            score += 10
        }

        if (score > bestScore) {
            bestScore = score
            bestName = candidate.name
        }
    }

    return bestName
}

internal fun shouldAttachFullScreenIntent(envelope: DeclarativeAlertEnvelope): Boolean {
    if (envelope.behavior == AlertBehavior.CONTINUOUS_UNTIL_ACK) {
        return true
    }
    return envelope.forceMaxAlarmVolume &&
        envelope.category != "test_alarm" &&
        envelope.category != "customer_arrival_deferred"
}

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

    private val pendingAckTracker = PendingAckTracker(persistence = configStore)
    private val inFlightAckIds = ConcurrentHashMap.newKeySet<String>()
    private val ioExecutor = Executors.newSingleThreadScheduledExecutor()
    private val playbackLock = Any()
    private val playbackGeneration = AtomicInteger(0)
    private val currentlyPlaying = AtomicBoolean(false)

    @Volatile
    private var activeTrack: AudioTrack? = null

    @Volatile
    private var activeTts: TextToSpeech? = null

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
        if (pendingAckTracker.shouldSuppressAlert(
                alertId = envelope.alertId,
                isSilenceBehavior = envelope.behavior == AlertBehavior.SILENCE
            )
        ) {
            Log.i(TAG, "Suppressing local alert re-trigger for alertId=${envelope.alertId} while ack is pending.")
            return
        }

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
            pendingAckTracker.enqueue(envelope.alertId, envelope.ackEndpoint)
            dispatchAckPost(envelope.alertId, envelope.ackEndpoint)
        }
    }

    /**
     * Re-dispatches all due pending acks persisted across transient network failures or restarts.
     */
    fun flushPendingAcks() {
        val dueAcks = pendingAckTracker.getDuePendingAcks()
        if (dueAcks.isEmpty()) return
        Log.i(TAG, "Flushing ${dueAcks.size} pending alert ack(s).")
        for (entry in dueAcks) {
            dispatchAckPost(entry.alertId, entry.ackEndpoint)
        }
    }

    /**
     * Silences active alarm if targetAlertId is null/"*" or matches the currently playing alert.
     */
    fun silence(targetAlertId: String?) {
        if (targetAlertId == "*") {
            VoiceTriggerManager.getInstance(appContext).cancelCountdown()
        }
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
     * Runs the offline voice-activated deterrence sequence:
     * 1) Engage max alarm volume & route to builtin speaker
     * 2) 2s wailing siren
     * 3) TTS message1 on STREAM_ALARM
     * 4) 2s burst alarm
     * 5) TTS message2 on STREAM_ALARM
     * Always restores volume and invokes onComplete() in finally.
     */
    fun triggerVoiceDeterrenceSequence(
        message1: String,
        message2: String,
        onComplete: () -> Unit
    ) {
        if (isAdminAudioSuppressed()) {
            try {
                onComplete()
            } catch (t: Throwable) {
                Log.e(TAG, "Voice deterrence onComplete callback error", t)
            }
            return
        }

        val gen = playbackGeneration.incrementAndGet()
        synchronized(playbackLock) {
            stopAudioAndVibrationLocked()
            activeAlertId = "voice_deterrence:${System.currentTimeMillis()}"
            activeBehavior = AlertBehavior.BURST
            currentlyPlaying.set(true)
            volumeTracker.engageMaxVolume()
        }

        val thread = Thread({
            var track: AudioTrack? = null
            var tts: TextToSpeech? = null
            try {
                val sampleRate = SAMPLE_RATE_HZ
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

                track = AudioTrack.Builder()
                    .setAudioAttributes(audioAttributes)
                    .setAudioFormat(format)
                    .setBufferSizeInBytes(minBufBytes)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build()

                routeToBuiltinSpeakerIfAvailable(track)

                var shouldPlay = false
                synchronized(playbackLock) {
                    if (playbackGeneration.get() == gen) {
                        activeTrack = track
                        shouldPlay = true
                    }
                }

                if (shouldPlay && track.state == AudioTrack.STATE_INITIALIZED) {
                    track.play()

                    // 1) 2-second sharp police siren
                    val siren2s = synthesizePoliceSirenPcm(sampleRate, 2000)
                    writeSamplesInterruptibly(track, siren2s, 2048, gen, System.currentTimeMillis(), null)

                    // 2) Initialize TTS with strong loud male voice and speak message1
                    val initStatus = AtomicInteger(TextToSpeech.ERROR)
                    if (playbackGeneration.get() == gen) {
                        val initLatch = CountDownLatch(1)
                        tts = TextToSpeech(appContext) { status ->
                            initStatus.set(status)
                            initLatch.countDown()
                        }
                        initLatch.await(5_000L, TimeUnit.MILLISECONDS)

                        if (initStatus.get() == TextToSpeech.SUCCESS && playbackGeneration.get() == gen) {
                            val activeTtsInstance = tts
                            activeTtsInstance.setAudioAttributes(
                                AudioAttributes.Builder()
                                    .setUsage(AudioAttributes.USAGE_ALARM)
                                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                                    .build()
                            )
                            val preferredLocale = Locale.getDefault()
                            activeTtsInstance.language = preferredLocale
                            try {
                                val availableVoices = activeTtsInstance.voices
                                val candidates = availableVoices?.map { voice ->
                                    VoiceCandidate(
                                        name = voice.name,
                                        locale = voice.locale,
                                        isNetworkConnectionRequired = voice.isNetworkConnectionRequired,
                                        features = voice.features
                                    )
                                }
                                val selectedVoiceName = selectStrongMaleVoiceName(candidates, preferredLocale)
                                if (selectedVoiceName != null) {
                                    val matchedVoice = availableVoices?.firstOrNull { it.name == selectedVoiceName }
                                    if (matchedVoice != null) {
                                        activeTtsInstance.voice = matchedVoice
                                        Log.i(TAG, "Selected strong male TTS voice: ${matchedVoice.name}")
                                    }
                                }
                            } catch (t: Throwable) {
                                Log.w(TAG, "Unable to query or assign strong male TTS voice", t)
                            }
                            activeTtsInstance.setPitch(0.82f)
                            activeTtsInstance.setSpeechRate(0.95f)
                            synchronized(playbackLock) {
                                if (playbackGeneration.get() == gen) {
                                    activeTts = activeTtsInstance
                                }
                            }
                            speakAndAwait(activeTtsInstance, message1, "voice_deterrence_msg1_$gen", gen)
                        } else {
                            Log.w(TAG, "TTS init failed or timed out (status=${initStatus.get()})")
                        }
                    }

                    // 3) Two sharp, short police siren bursts in between (850ms -> 220ms silence -> 850ms)
                    if (playbackGeneration.get() == gen) {
                        val burst850 = synthesizePoliceSirenPcm(sampleRate, 850)
                        val silence220 = ShortArray((sampleRate * 220) / 1000)
                        writeSamplesInterruptibly(track, burst850, 2048, gen, System.currentTimeMillis(), null)
                        if (playbackGeneration.get() == gen) {
                            writeSamplesInterruptibly(track, silence220, 2048, gen, System.currentTimeMillis(), null)
                        }
                        if (playbackGeneration.get() == gen) {
                            writeSamplesInterruptibly(track, burst850, 2048, gen, System.currentTimeMillis(), null)
                        }
                    }

                    // 4) Speak message2
                    if (playbackGeneration.get() == gen && initStatus.get() == TextToSpeech.SUCCESS) {
                        val activeTtsInstance = tts
                        if (activeTtsInstance != null) {
                            speakAndAwait(activeTtsInstance, message2, "voice_deterrence_msg2_$gen", gen)
                        }
                    }
                } else if (shouldPlay) {
                    Log.w(TAG, "Voice deterrence AudioTrack failed to initialize (state=${track.state})")
                }
            } catch (t: Throwable) {
                Log.e(TAG, "Voice deterrence sequence error", t)
            } finally {
                synchronized(playbackLock) {
                    if (activeTrack === track) {
                        activeTrack = null
                    }
                    if (activeTts === tts) {
                        activeTts = null
                    }
                    if (playbackGeneration.get() == gen) {
                        currentlyPlaying.set(false)
                        activeAlertId = null
                        activeBehavior = null
                        cancelVibration()
                        volumeTracker.restoreVolumeIfOverridden()
                    }
                }
                try {
                    tts?.stop()
                    tts?.shutdown()
                } catch (_: Exception) {
                }
                safeReleaseTrack(track)
                try {
                    onComplete()
                } catch (t: Throwable) {
                    Log.e(TAG, "Voice deterrence onComplete callback error", t)
                }
            }
        }, "UserVoiceDeterrence-$gen")
        thread.isDaemon = true
        thread.priority = Thread.MAX_PRIORITY
        thread.start()
    }

    private fun playPcmForDuration(
        track: AudioTrack,
        samples: ShortArray,
        durationMs: Long,
        generation: Int
    ) {
        val startedAtMs = System.currentTimeMillis()
        while (playbackGeneration.get() == generation &&
            System.currentTimeMillis() - startedAtMs < durationMs
        ) {
            writeSamplesInterruptibly(track, samples, 2048, generation, startedAtMs, durationMs)
        }
    }

    private fun speakAndAwait(
        tts: TextToSpeech,
        text: String,
        utteranceId: String,
        generation: Int
    ) {
        if (text.isBlank() || playbackGeneration.get() != generation) return
        val doneLatch = CountDownLatch(1)
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) {}
            override fun onDone(id: String?) {
                if (id == utteranceId) doneLatch.countDown()
            }

            @Deprecated("Deprecated in Java")
            override fun onError(id: String?) {
                if (id == utteranceId) doneLatch.countDown()
            }

            override fun onError(id: String?, errorCode: Int) {
                if (id == utteranceId) doneLatch.countDown()
            }

            override fun onStop(id: String?, interrupted: Boolean) {
                if (id == utteranceId) doneLatch.countDown()
            }
        })

        val params = Bundle().apply {
            putInt(TextToSpeech.Engine.KEY_PARAM_STREAM, AudioManager.STREAM_ALARM)
            putFloat(TextToSpeech.Engine.KEY_PARAM_VOLUME, 1.0f)
        }
        val speakResult = tts.speak(text, TextToSpeech.QUEUE_FLUSH, params, utteranceId)
        if (speakResult != TextToSpeech.SUCCESS) {
            Log.w(TAG, "TextToSpeech.speak failed with code=$speakResult for $utteranceId")
            return
        }

        val deadlineMs = System.currentTimeMillis() + 20_000L
        while (playbackGeneration.get() == generation && System.currentTimeMillis() < deadlineMs) {
            if (doneLatch.await(200L, TimeUnit.MILLISECONDS)) {
                break
            }
        }
    }

    /**
     * Synchronously stops any ringing alarm and restores STREAM_ALARM before WebRTC
     * voice communication claims MODE_IN_COMMUNICATION audio focus.
     */
    fun stopAndRestoreForVoiceCall() {
        stopPlaybackInternal(cancelNotification = true, dismissFullScreenUi = true)
    }

    private fun isAdminAudioSuppressed(): Boolean =
        configStore.authRole == "admin" && !configStore.audibleNotificationsEnabled

    private fun startPlayback(envelope: DeclarativeAlertEnvelope) {
        ensureAlertNotificationChannel()
        if (isAdminAudioSuppressed()) {
            synchronized(playbackLock) {
                playbackGeneration.incrementAndGet()
                currentlyPlaying.set(false)
                activeAlertId = null
                activeBehavior = null
                stopAudioAndVibrationLocked()
                volumeTracker.restoreVolumeIfOverridden()
            }
            postAlertNotification(envelope)
            return
        }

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
        }, "UserAlarmPcm-$gen")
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

            var shouldPlay = false
            synchronized(playbackLock) {
                if (playbackGeneration.get() == generation) {
                    activeTrack = track
                    shouldPlay = true
                }
            }

            if (shouldPlay && track.state == AudioTrack.STATE_INITIALIZED) {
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
            } else if (shouldPlay) {
                Log.w(TAG, "Hardware AudioTrack failed to initialize for ${envelope.alertId} (state=${track.state})")
            }
        } catch (t: Throwable) {
            Log.e(TAG, "Hardware AudioTrack alarm playback error for ${envelope.alertId}", t)
        } finally {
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
            safeReleaseTrack(track)
            if (completedNaturally && envelope.category == "test_alarm") {
                NotificationManagerCompat.from(appContext).cancel(ALERT_NOTIFICATION_ID)
            }
        }
    }

    private fun safeReleaseTrack(track: AudioTrack?) {
        if (track == null) return
        if (track.state == AudioTrack.STATE_INITIALIZED && track.playState == AudioTrack.PLAYSTATE_PLAYING) {
            try {
                track.pause()
            } catch (_: Exception) {
            }
            try {
                track.flush()
            } catch (_: Exception) {
            }
        }
        if (track.state != AudioTrack.STATE_UNINITIALIZED) {
            try {
                track.release()
            } catch (_: Exception) {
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
        if (track != null &&
            track.state == AudioTrack.STATE_INITIALIZED &&
            track.playState == AudioTrack.PLAYSTATE_PLAYING
        ) {
            try {
                track.pause()
            } catch (_: Exception) {
            }
            try {
                track.flush()
            } catch (_: Exception) {
            }
        }
        val tts = activeTts
        activeTts = null
        if (tts != null) {
            try {
                tts.stop()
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

        val ackServiceIntent = Intent(appContext, UserEventForegroundService::class.java).apply {
            action = UserEventForegroundService.ACTION_ACK_ALERT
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
            envelope.category == "booking_end_warning" -> "Open"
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

        if (envelope.behavior == AlertBehavior.CONTINUOUS_UNTIL_ACK && !requiresMessage) {
            val silenceLabel = if (envelope.category == "booking_end_warning") "OK" else "Silence & Ack"
            builder.addAction(R.drawable.ic_stat_alarm, silenceLabel, ackPendingIntent)
        }

        if (shouldAttachFullScreenIntent(envelope)) {
            builder.setFullScreenIntent(fullScreenPendingIntent, true)
        }

        NotificationManagerCompat.from(appContext).notify(ALERT_NOTIFICATION_ID, builder.build())
    }

    private fun dispatchAckPost(alertId: String, ackEndpoint: String) {
        if (!ackEndpoint.startsWith("/")) {
            Log.w(TAG, "Cannot dispatch ackEndpoint=$ackEndpoint: invalid relative path.")
            pendingAckTracker.remove(alertId)
            return
        }

        val origin = configStore.serverOrigin
        val sessionCookie = configStore.sessionCookieValue
        if (origin.isEmpty() || sessionCookie.isEmpty()) {
            Log.w(TAG, "Deferring ackEndpoint=$ackEndpoint for alertId=$alertId: missing authenticated session.")
            return
        }

        ioExecutor.execute {
            if (!inFlightAckIds.add(alertId)) {
                return@execute
            }
            try {
                if (!pendingAckTracker.isPending(alertId)) {
                    return@execute
                }
                val url = "$origin$ackEndpoint"
                val req = Request.Builder()
                    .url(url)
                    .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$sessionCookie")
                    .post("{}".toRequestBody("application/json; charset=utf-8".toMediaType()))
                    .build()
                ackHttpClient.newCall(req).execute().use { resp ->
                    when {
                        PendingAckTracker.isTerminalHttpStatus(resp.code) -> {
                            pendingAckTracker.remove(alertId)
                            Log.i(TAG, "ackEndpoint POST $ackEndpoint terminal (${resp.code}) for alertId=$alertId")
                        }
                        resp.code == 401 || resp.code == 403 -> {
                            pendingAckTracker.remove(alertId)
                            Log.w(
                                TAG,
                                "ackEndpoint POST $ackEndpoint rejected with HTTP ${resp.code} (session expired/revoked); dropping pending ack for alertId=$alertId"
                            )
                        }
                        else -> {
                            Log.e(TAG, "ackEndpoint POST $ackEndpoint failed with HTTP ${resp.code} for alertId=$alertId")
                            scheduleAckRetry(alertId, ackEndpoint)
                        }
                    }
                }
            } catch (t: Throwable) {
                Log.e(TAG, "ackEndpoint POST $ackEndpoint network error for alertId=$alertId", t)
                scheduleAckRetry(alertId, ackEndpoint)
            } finally {
                inFlightAckIds.remove(alertId)
            }
        }
    }

    private fun scheduleAckRetry(alertId: String, ackEndpoint: String) {
        val delayMs = pendingAckTracker.recordFailureAndGetRetryDelayMs(alertId)
        if (delayMs == null) {
            Log.w(TAG, "Dropping pending ack for alertId=$alertId after max attempts/age.")
            return
        }
        Log.i(TAG, "Scheduling ack retry for alertId=$alertId in ${delayMs}ms.")
        ioExecutor.schedule({
            dispatchAckPost(alertId, ackEndpoint)
        }, delayMs, TimeUnit.MILLISECONDS)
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

    private fun synthesizePoliceSirenPcm(
        sampleRate: Int,
        durationMs: Int,
        yelpHz: Double = 3.2
    ): ShortArray {
        val totalSamples = (sampleRate * durationMs) / 1000
        if (totalSamples <= 0) return ShortArray(0)
        val buffer = ShortArray(totalSamples)
        val fadeSamples = (sampleRate * 8) / 1000 // ~8ms de-click envelope
        var phase = 0.0

        for (i in 0 until totalSamples) {
            val t = i.toDouble() / sampleRate.toDouble()
            val sweep = 0.5 - 0.5 * cos(2.0 * PI * yelpHz * t)
            val freq = 900.0 + (1950.0 - 900.0) * sweep
            phase += 2.0 * PI * freq / sampleRate.toDouble()

            val wave = sin(phase) + 0.32 * sin(3.0 * phase) + 0.14 * sin(5.0 * phase)
            val env = when {
                fadeSamples > 0 && i < fadeSamples -> i.toDouble() / fadeSamples.toDouble()
                fadeSamples > 0 && i > totalSamples - fadeSamples -> (totalSamples - i).toDouble() / fadeSamples.toDouble()
                else -> 1.0
            }.coerceIn(0.0, 1.0)

            val sampleVal = (wave * 26000.0 * env)
                .toInt()
                .coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
            buffer[i] = sampleVal.toShort()
        }
        return buffer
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

    private fun synthesizeAdminWakeupAlarmPcm(sampleRate: Int): ShortArray {
        val durationMs = 2200
        val totalSamples = (sampleRate * durationMs) / 1000
        if (totalSamples <= 0) return ShortArray(0)
        val buffer = ShortArray(totalSamples)
        val cycleSec = durationMs.toDouble() / 1000.0
        val fadeSamples = (sampleRate * 8) / 1000 // 8ms de-click envelope
        val pulsePeriodSec = 0.22 // 10 sharp pulsing chirps per 2.2s cycle
        var sirenPhase = 0.0
        var squealPhase = 0.0

        for (i in 0 until totalSamples) {
            val t = i.toDouble() / sampleRate.toDouble()

            // Layer 1: Sweeping air raid siren (520 Hz -> 1,450 Hz -> 520 Hz)
            val sweep = 0.5 - 0.5 * cos(2.0 * PI * (t / cycleSec))
            val sirenFreq = 520.0 + (1450.0 - 520.0) * sweep
            sirenPhase += 2.0 * PI * sirenFreq / sampleRate.toDouble()
            val sirenWave = 0.62 * sin(sirenPhase) +
                0.26 * sin(2.0 * sirenPhase) +
                0.12 * sin(3.0 * sirenPhase)

            // Layer 2: Piercing high-pitched warbling piezo squeal (3,100-3,850 Hz, 14 Hz warble + sharp pulse)
            val warble = 0.5 - 0.5 * cos(2.0 * PI * 14.0 * t)
            val squealFreq = 3100.0 + (3850.0 - 3100.0) * warble
            squealPhase += 2.0 * PI * squealFreq / sampleRate.toDouble()
            val squealWave = (
                sin(squealPhase) +
                    0.33 * sin(3.0 * squealPhase) +
                    0.15 * sin(5.0 * squealPhase)
                ) / 1.48

            val pulsePos = (t % pulsePeriodSec) / pulsePeriodSec
            val pulseEnv = when {
                pulsePos < 0.04 -> 0.15 + 0.85 * (pulsePos / 0.04)
                pulsePos < 0.66 -> 1.0
                pulsePos < 0.72 -> 1.0 - 0.85 * ((pulsePos - 0.66) / 0.06)
                else -> 0.15
            }

            val mixed = (0.52 * sirenWave + 0.48 * squealWave * pulseEnv).coerceIn(-1.0, 1.0)
            val env = when {
                fadeSamples > 0 && i < fadeSamples -> i.toDouble() / fadeSamples.toDouble()
                fadeSamples > 0 && i > totalSamples - fadeSamples -> (totalSamples - i).toDouble() / fadeSamples.toDouble()
                else -> 1.0
            }.coerceIn(0.0, 1.0)

            val sampleVal = (mixed * 0.96 * env * Short.MAX_VALUE.toDouble())
                .toInt()
                .coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
            buffer[i] = sampleVal.toShort()
        }
        return buffer
    }

    private fun synthesizeContinuousSirenPcm(sampleRate: Int, category: String): ShortArray {
        if (category == "admin_alarm") {
            return synthesizeAdminWakeupAlarmPcm(sampleRate)
        }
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
