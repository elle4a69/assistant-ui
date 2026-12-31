package au.assistantui.employee

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.pm.PackageInfoCompat
import com.google.android.material.bottomsheet.BottomSheetDialog

class ReadinessSheet(
    private val activity: AppCompatActivity,
    private val configStore: ConfigStore,
    private val onRequestPermission: (String) -> Unit,
    private val onSwitchServerOrLogout: () -> Unit,
    private val onTriggerAppUpdate: () -> Unit = {}
) {
    private var dialog: BottomSheetDialog? = null
    private var contentContainer: LinearLayout? = null

    fun show() {
        dialog?.dismiss()
        val sheet = BottomSheetDialog(activity)
        val scroll = ScrollView(activity).apply {
            setBackgroundColor(Color.parseColor("#0F172A"))
        }
        val root = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(20), dp(20), dp(28))
        }
        contentContainer = root
        populateContent(root)
        scroll.addView(root)
        sheet.setContentView(scroll)
        dialog = sheet
        sheet.show()
    }

    fun refreshIfShowing() {
        val currentDialog = dialog
        val root = contentContainer
        if (currentDialog != null && currentDialog.isShowing && root != null) {
            root.removeAllViews()
            populateContent(root)
        }
    }

    fun dismiss() {
        dialog?.dismiss()
        dialog = null
    }

    private fun populateContent(root: LinearLayout) {
        val header = TextView(activity).apply {
            text = "Device Readiness & Hardware Alarms"
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 20f)
            typeface = Typeface.DEFAULT_BOLD
        }
        root.addView(header)

        val sub = TextView(activity).apply {
            val sseState = if (configStore.sseConnected) "Live SSE Connected" else "SSE Connecting / Idle"
            val serverLabel = configStore.serverOrigin.ifEmpty { "Not configured" }
            text = "Server: $serverLabel • $sseState"
            setTextColor(Color.parseColor("#94A3B8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setPadding(0, dp(4), 0, dp(16))
        }
        root.addView(sub)

        val installedVersionCode = try {
            val pkgInfo = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                activity.packageManager.getPackageInfo(
                    activity.packageName,
                    PackageManager.PackageInfoFlags.of(0)
                )
            } else {
                @Suppress("DEPRECATION")
                activity.packageManager.getPackageInfo(activity.packageName, 0)
            }
            PackageInfoCompat.getLongVersionCode(pkgInfo)
        } catch (_: Throwable) {
            0L
        }
        val availableUpdate = if (installedVersionCode > 0L) {
            configStore.getAvailableAppUpdate(installedVersionCode)
        } else {
            null
        }
        if (availableUpdate != null) {
            root.addView(
                buildGateCard(
                    title = "App Update Available (v${availableUpdate.versionName})",
                    ready = false,
                    detail = "A new Assistant User APK (v${availableUpdate.versionName}) is available. Tap below to download and install.",
                    buttonLabel = "Update Now",
                    onAction = {
                        dismiss()
                        onTriggerAppUpdate()
                    }
                )
            )
        }

        val nm = activity.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val pm = activity.getSystemService(Context.POWER_SERVICE) as PowerManager

        // 1. Notifications
        val notifRuntimeOk = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                activity,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
        val notifReady = notifRuntimeOk && NotificationManagerCompat.from(activity).areNotificationsEnabled()
        root.addView(
            buildGateCard(
                title = "1. Critical Alert Notifications",
                ready = notifReady,
                detail = "Required to display persistent monitor status and incoming call/arrival banners.",
                buttonLabel = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !notifRuntimeOk) {
                    "Grant Notification Permission"
                } else {
                    "Open Notification Settings"
                },
                onAction = {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !notifRuntimeOk) {
                        onRequestPermission(Manifest.permission.POST_NOTIFICATIONS)
                    } else {
                        openAppNotificationSettings()
                    }
                }
            )
        )

        // 2. SMS Offline Trigger + Android 13+ Restricted Settings Guide
        val smsReady = ContextCompat.checkSelfPermission(
            activity,
            Manifest.permission.RECEIVE_SMS
        ) == PackageManager.PERMISSION_GRANTED
        val smsHelperText = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !smsReady) {
            "Offline backup alarm when mobile data drops.\n" +
                "Android 13+ sideloaded APK steps:\n" +
                "1. Tap 'Open App Info' below.\n" +
                "2. Tap the 3-dot menu (top-right corner).\n" +
                "3. Tap 'Allow restricted settings' and confirm PIN/biometrics.\n" +
                "4. Return here and tap 'Grant SMS Permission'."
        } else {
            "Offline backup alarm triggered by configured SMS sender numbers when internet drops."
        }
        root.addView(
            buildGateCard(
                title = "2. Offline SMS Backup Trigger",
                ready = smsReady,
                detail = smsHelperText,
                buttonLabel = "Grant SMS Permission",
                onAction = { onRequestPermission(Manifest.permission.RECEIVE_SMS) },
                secondaryButtonLabel = if (!smsReady) "Open App Info (Allow Restricted Settings)" else null,
                onSecondaryAction = if (!smsReady) ({ openAppDetailsSettings() }) else null
            )
        )

        // 3. Do Not Disturb / Volume Policy Access
        val dndReady = nm.isNotificationPolicyAccessGranted
        root.addView(
            buildGateCard(
                title = "3. Do Not Disturb & 100% Alarm Override",
                ready = dndReady,
                detail = "Allows arrival and call alarms to sound at 100% speaker volume even when silent/DND is active, restoring previous volume automatically.",
                buttonLabel = "Grant DND Policy Access",
                onAction = {
                    safeStartSettings(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS))
                }
            )
        )

        // 4. Full-Screen Lockscreen Intent (API 34+)
        val fsiReady = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            nm.canUseFullScreenIntent()
        } else {
            true
        }
        root.addView(
            buildGateCard(
                title = "4. Lockscreen Full-Screen Wake",
                ready = fsiReady,
                detail = "Wakes the screen for incoming customer voice calls and arrivals while locked.",
                buttonLabel = "Manage Full-Screen Intent",
                onAction = {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                        val intent = Intent(
                            Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT,
                            Uri.parse("package:${activity.packageName}")
                        )
                        safeStartSettings(intent)
                    } else {
                        openAppNotificationSettings()
                    }
                }
            )
        )

        // 5. Voice Call Microphone
        val micReady = ContextCompat.checkSelfPermission(
            activity,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        root.addView(
            buildGateCard(
                title = "5. Anonymized Voice Call Microphone",
                ready = micReady,
                detail = "Enables two-way in-app WebRTC voice calls with customers without sharing phone numbers.",
                buttonLabel = "Grant Microphone Permission",
                onAction = { onRequestPermission(Manifest.permission.RECORD_AUDIO) }
            )
        )

        // 6. Unrestricted Battery
        val batteryReady = pm.isIgnoringBatteryOptimizations(activity.packageName)
        root.addView(
            buildGateCard(
                title = "6. Unrestricted Background Battery",
                ready = batteryReady,
                detail = "Prevents OEM battery savers from suspending the live SSE event stream while pocketed.",
                buttonLabel = "Allow Unrestricted Battery",
                onAction = { requestIgnoreBatteryOptimizations() }
            )
        )

        // Test 100% Volume Alarm Action
        val testAlarmBtn = Button(activity).apply {
            text = "Test 100% Volume Alarm"
            isAllCaps = false
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(16), dp(14), dp(16), dp(14))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#0D9488"))
            }
            setOnClickListener {
                AlarmEngine.getInstance(activity).triggerTestAlarm()
            }
        }
        root.addView(
            testAlarmBtn,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(8)
                bottomMargin = dp(10)
            }
        )

        if (configStore.authRole == "admin") {
            val toggleCard = LinearLayout(activity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(14), dp(12), dp(14), dp(12))
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(12).toFloat()
                    setColor(Color.parseColor("#1E293B"))
                    setStroke(dp(1), Color.parseColor("#334155"))
                }
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { bottomMargin = dp(10) }
            }

            val labelCol = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                    .apply { rightMargin = dp(12) }
            }
            labelCol.addView(TextView(activity).apply {
                text = "Audible Notifications"
                setTextColor(Color.WHITE)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
                typeface = Typeface.DEFAULT_BOLD
            })
            labelCol.addView(TextView(activity).apply {
                text = "Admin device only. When off, visual notifications still appear without siren or vibration."
                setTextColor(Color.parseColor("#94A3B8"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                setPadding(0, dp(2), 0, 0)
            })
            toggleCard.addView(labelCol)

            val audibleSwitch = Switch(activity).apply {
                isChecked = configStore.audibleNotificationsEnabled
                setOnCheckedChangeListener { _, isChecked ->
                    configStore.audibleNotificationsEnabled = isChecked
                    if (!isChecked) {
                        AlarmEngine.getInstance(activity).silence("*")
                    }
                }
            }
            toggleCard.addView(audibleSwitch)
            root.addView(toggleCard)
        }

        if (configStore.hasAuthenticatedSession() && configStore.canLogout) {
            val logoutBtn = Button(activity).apply {
                text = "Sign Out / Change Server URL"
                isAllCaps = false
                setTextColor(Color.parseColor("#FCA5A5"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                setPadding(dp(14), dp(12), dp(14), dp(12))
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(12).toFloat()
                    setColor(Color.parseColor("#1E293B"))
                    setStroke(dp(1), Color.parseColor("#7F1D1D"))
                }
                setOnClickListener {
                    dismiss()
                    onSwitchServerOrLogout()
                }
            }
            root.addView(
                logoutBtn,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { bottomMargin = dp(8) }
            )
        }

        val closeBtn = Button(activity).apply {
            text = "Done"
            isAllCaps = false
            setTextColor(Color.parseColor("#CBD5E1"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#334155"))
            }
            setOnClickListener { dismiss() }
        }
        root.addView(
            closeBtn,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )
    }

    private fun buildGateCard(
        title: String,
        ready: Boolean,
        detail: String,
        buttonLabel: String,
        onAction: () -> Unit,
        secondaryButtonLabel: String? = null,
        onSecondaryAction: (() -> Unit)? = null
    ): LinearLayout {
        val card = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(12), dp(14), dp(12))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#1E293B"))
                setStroke(
                    dp(1),
                    if (ready) Color.parseColor("#0F766E") else Color.parseColor("#B45309")
                )
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(10) }
        }

        val row = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        val titleView = TextView(activity).apply {
            text = title
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            typeface = Typeface.DEFAULT_BOLD
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        row.addView(titleView)

        val pill = TextView(activity).apply {
            text = if (ready) "READY" else "ACTION NEEDED"
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(8), dp(3), dp(8), dp(3))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(999).toFloat()
                setColor(if (ready) Color.parseColor("#059669") else Color.parseColor("#D97706"))
            }
        }
        row.addView(pill)
        card.addView(row)

        val detailView = TextView(activity).apply {
            text = detail
            setTextColor(Color.parseColor("#CBD5E1"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setPadding(0, dp(6), 0, dp(8))
        }
        card.addView(detailView)

        if (!ready) {
            val actionBtn = Button(activity).apply {
                text = buttonLabel
                isAllCaps = false
                setTextColor(Color.WHITE)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(8).toFloat()
                    setColor(Color.parseColor("#0284C7"))
                }
                setOnClickListener { onAction() }
            }
            card.addView(
                actionBtn,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                )
            )

            if (secondaryButtonLabel != null && onSecondaryAction != null) {
                val secBtn = Button(activity).apply {
                    text = secondaryButtonLabel
                    isAllCaps = false
                    setTextColor(Color.parseColor("#E2E8F0"))
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.RECTANGLE
                        cornerRadius = dp(8).toFloat()
                        setColor(Color.parseColor("#334155"))
                    }
                    setOnClickListener { onSecondaryAction() }
                }
                card.addView(
                    secBtn,
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT
                    ).apply { topMargin = dp(6) }
                )
            }
        }

        return card
    }

    private fun openAppNotificationSettings() {
        val intent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
            putExtra(Settings.EXTRA_APP_PACKAGE, activity.packageName)
        }
        safeStartSettings(intent)
    }

    private fun openAppDetailsSettings() {
        val intent = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.parse("package:${activity.packageName}")
        )
        safeStartSettings(intent)
    }

    @SuppressLint("BatteryLife")
    private fun requestIgnoreBatteryOptimizations() {
        val direct = Intent(
            Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
            Uri.parse("package:${activity.packageName}")
        )
        try {
            activity.startActivity(direct)
        } catch (_: Exception) {
            safeStartSettings(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    private fun safeStartSettings(intent: Intent) {
        try {
            activity.startActivity(intent)
        } catch (_: Exception) {
            try {
                activity.startActivity(Intent(Settings.ACTION_SETTINGS))
            } catch (_: Exception) {
            }
        }
    }

    private fun dp(value: Int): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            activity.resources.displayMetrics
        ).toInt()
    }
}
