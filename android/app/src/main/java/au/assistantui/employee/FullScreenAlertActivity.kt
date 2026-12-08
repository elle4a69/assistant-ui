package au.assistantui.employee

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

class FullScreenAlertActivity : AppCompatActivity() {

    private var currentEnvelope: DeclarativeAlertEnvelope? = null

    private val backPressedCallback = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() {
            // Back-button dismissal is disabled when message reply is required.
        }
    }

    private val dismissReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == AlarmEngine.ACTION_DISMISS_ALERT_UI) {
                finish()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        configureLockscreenWake()
        super.onCreate(savedInstanceState)

        onBackPressedDispatcher.addCallback(this, backPressedCallback)

        ContextCompat.registerReceiver(
            this,
            dismissReceiver,
            IntentFilter(AlarmEngine.ACTION_DISMISS_ALERT_UI),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )

        renderEnvelopeFromIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        renderEnvelopeFromIntent(intent)
    }

    override fun onDestroy() {
        try {
            unregisterReceiver(dismissReceiver)
        } catch (_: Exception) {
        }
        super.onDestroy()
    }

    private fun configureLockscreenWake() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(
                WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or
                    WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
            )
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    private fun renderEnvelopeFromIntent(sourceIntent: Intent?) {
        val rawJson = sourceIntent?.getStringExtra(AlarmEngine.EXTRA_ENVELOPE_JSON)
        val parsed = if (!rawJson.isNullOrBlank()) {
            try {
                DeclarativeAlertEnvelope.fromJsonString(rawJson)
            } catch (_: Exception) {
                ConfigStore(this).activeAlertEnvelope
            }
        } else {
            ConfigStore(this).activeAlertEnvelope
        }

        if (parsed == null) {
            finish()
            return
        }
        currentEnvelope = parsed

        val requiresMessage = parsed.alertMode == "require_message" || !parsed.allowAck
        backPressedCallback.isEnabled = requiresMessage

        val isIncomingCall = parsed.category == "incoming_call"
        val isBookingEndWarning = parsed.category == "booking_end_warning"
        val accentColor = if (isIncomingCall) Color.parseColor("#0284C7") else Color.parseColor("#DC2626")

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(Color.parseColor("#0F172A"))
        }

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(24), dp(36), dp(24), dp(36))
        }

        val badgeText = when (parsed.category) {
            "incoming_call" -> "INCOMING VOICE CALL"
            "booking_end_warning" -> "BOOKING ENDING (5M)"
            "arrival" -> "CUSTOMER ARRIVED"
            "arrival_message" -> "NEW ARRIVAL MESSAGE"
            "new_booking" -> "NEW BOOKING"
            "offline_sms" -> "OFFLINE SMS TRIGGER"
            else -> "URGENT EMPLOYEE ALERT"
        }

        val badge = TextView(this).apply {
            text = badgeText
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(14), dp(6), dp(14), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(999).toFloat()
                setColor(accentColor)
            }
        }
        container.addView(
            badge,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(20) }
        )

        val titleView = TextView(this).apply {
            text = parsed.title
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 28f)
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
        }
        container.addView(
            titleView,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(18) }
        )

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(18), dp(20), dp(18))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(16).toFloat()
                setColor(Color.parseColor("#1E293B"))
                setStroke(dp(1), Color.parseColor("#334155"))
            }
        }

        val lines = parsed.bodyLines.ifEmpty {
            listOf("Open Employee Workspace to review live details.")
        }
        for (line in lines) {
            val lineView = TextView(this).apply {
                text = line
                setTextColor(Color.parseColor("#E2E8F0"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
                setPadding(0, dp(4), 0, dp(4))
            }
            card.addView(lineView)
        }
        container.addView(
            card,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(28) }
        )

        val primaryBtn = Button(this).apply {
            text = when {
                requiresMessage -> "Open & Message Client"
                isIncomingCall -> "Answer / Open Call"
                isBookingEndWarning -> "OK"
                else -> "Acknowledge & Open"
            }
            isAllCaps = false
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(20), dp(16), dp(20), dp(16))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(14).toFloat()
                setColor(Color.parseColor("#0D9488"))
            }
            setOnClickListener {
                if (isBookingEndWarning) {
                    AlarmEngine.getInstance(this@FullScreenAlertActivity)
                        .acknowledgeAlert(parsed, postAckEndpoint = true)
                    finish()
                } else {
                    acknowledgeAndNavigate(parsed, acknowledge = !requiresMessage)
                }
            }
        }
        container.addView(
            primaryBtn,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(12) }
        )

        val silenceOnlyBtn = Button(this).apply {
            text = "Acknowledge & Silence Only"
            visibility = if (requiresMessage || isBookingEndWarning) View.GONE else View.VISIBLE
            isAllCaps = false
            setTextColor(Color.parseColor("#CBD5E1"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setPadding(dp(16), dp(12), dp(16), dp(12))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#334155"))
            }
            setOnClickListener {
                AlarmEngine.getInstance(this@FullScreenAlertActivity)
                    .acknowledgeAlert(parsed, postAckEndpoint = true)
                finish()
            }
        }
        container.addView(
            silenceOnlyBtn,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )

        scroll.addView(container)
        setContentView(scroll)
    }

    private fun acknowledgeAndNavigate(
        envelope: DeclarativeAlertEnvelope,
        acknowledge: Boolean = true
    ) {
        if (acknowledge) {
            AlarmEngine.getInstance(this).acknowledgeAlert(envelope, postAckEndpoint = true)
        }

        val openMain = {
            val mainIntent = Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                    Intent.FLAG_ACTIVITY_SINGLE_TOP or
                    Intent.FLAG_ACTIVITY_CLEAR_TOP
                putExtra(MainActivity.EXTRA_DEEP_LINK_PATH, envelope.deepLinkPath)
            }
            startActivity(mainIntent)
            finish()
        }

        val km = getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager
        if (km != null && km.isKeyguardLocked) {
            km.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() {
                    openMain()
                }

                override fun onDismissCancelled() {
                    openMain()
                }

                override fun onDismissError() {
                    openMain()
                }
            })
        } else {
            openMain()
        }
    }

    private fun dp(value: Int): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            resources.displayMetrics
        ).toInt()
    }
}
