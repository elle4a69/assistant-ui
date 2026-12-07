package au.assistantui.employee

import android.app.ForegroundServiceStartNotAllowedException
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PowerManager
import android.provider.Telephony
import android.util.Log
import androidx.core.content.ContextCompat

class SmsTriggerReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) {
            return
        }

        val messages = Telephony.Sms.Intents.getMessagesFromIntent(intent)
        if (messages.isNullOrEmpty()) {
            return
        }

        val configStore = ConfigStore(context)
        val configuredSenders = configStore.arrivalTriggerSmsNumbers
        if (configuredSenders.isEmpty()) {
            return
        }
        val configuredKeywords = configStore.arrivalTriggerSmsKeywords

        val groupedBySender = linkedMapOf<String, StringBuilder>()
        for (msg in messages) {
            val sender = msg.OriginatingAddressOrDisplay()
            if (sender.isEmpty()) continue
            groupedBySender.getOrPut(sender) { StringBuilder() }
                .append(msg.displayMessageBody ?: msg.messageBody.orEmpty())
        }

        for ((sender, bodyBuilder) in groupedBySender) {
            val fullBody = bodyBuilder.toString()
            if (!SmsTriggerMatcher.matches(sender, fullBody, configuredSenders, configuredKeywords)) {
                continue
            }

            acquireBoundedSmsWakeLock(context)

            val redactedPreview = PhoneNormalizer.redactPhoneNumbers(fullBody)
                .trim()
                .take(180)
                .ifEmpty { "Offline SMS arrival trigger matched." }

            val envelope = DeclarativeAlertEnvelope(
                alertId = "sms:${System.currentTimeMillis()}",
                eventType = "offline_sms",
                category = "offline_sms",
                behavior = AlertBehavior.CONTINUOUS_UNTIL_ACK,
                burstCount = 2,
                forceMaxAlarmVolume = true,
                title = "Customer Arrival (Offline SMS)",
                bodyLines = listOf(redactedPreview),
                deepLinkPath = "/arrivals"
            )

            val serviceIntent = Intent(context, EmployeeEventForegroundService::class.java).apply {
                action = EmployeeEventForegroundService.ACTION_OFFLINE_SMS_ALERT
                putExtra(AlarmEngine.EXTRA_ENVELOPE_JSON, envelope.toJsonString())
            }

            try {
                ContextCompat.startForegroundService(context, serviceIntent)
            } catch (e: Exception) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                    e is ForegroundServiceStartNotAllowedException
                ) {
                    Log.w(
                        TAG,
                        "OS blocked background FGS start on SMS trigger; invoking direct AlarmEngine + full-screen notification fallback",
                        e
                    )
                } else {
                    Log.e(
                        TAG,
                        "FGS start failed on SMS trigger; invoking direct AlarmEngine fallback",
                        e
                    )
                }
                AlarmEngine.getInstance(context).handleEnvelope(envelope)
            }
            break
        }
    }

    private fun android.telephony.SmsMessage.OriginatingAddressOrDisplay(): String {
        return (originatingAddress ?: displayOriginatingAddress).orEmpty().trim()
    }

    private fun acquireBoundedSmsWakeLock(context: Context) {
        try {
            val pm = context.getSystemService(Context.POWER_SERVICE) as PowerManager
            val wl = pm.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "AssistantUI:SmsTriggerWakeLock"
            )
            wl.setReferenceCounted(false)
            wl.acquire(SMS_WAKE_LOCK_TIMEOUT_MS)
        } catch (t: Throwable) {
            Log.w(TAG, "Unable to acquire 60s SMS wake lock", t)
        }
    }

    companion object {
        private const val TAG = "SmsTriggerReceiver"
        const val SMS_WAKE_LOCK_TIMEOUT_MS = 60_000L
    }
}
