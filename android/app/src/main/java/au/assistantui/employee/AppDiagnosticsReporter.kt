package au.assistantui.employee

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import android.util.Log
import androidx.core.content.pm.PackageInfoCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.time.Instant
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

object AppDiagnosticsReporter {

    private const val TAG = "AppDiagnosticsReporter"
    private const val PREFS_NAME = "assistant_ui_diagnostics"
    private const val KEY_PENDING_CRASH_REASON = "pending_crash_reason"
    private const val KEY_PENDING_CRASH_DETAIL = "pending_crash_detail"
    private const val KEY_PENDING_CRASH_OCCURRED_AT = "pending_crash_occurred_at"
    private const val KEY_LAST_EXIT_TIMESTAMP = "last_reported_exit_timestamp"
    private const val MAX_DETAIL_CHARS = 4000

    private val installed = AtomicBoolean(false)
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    private val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(10, TimeUnit.SECONDS)
        .build()

    fun install(context: Context) {
        if (!installed.compareAndSet(false, true)) return
        val appContext = context.applicationContext
        val previousHandler = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            try {
                val reason = buildString {
                    append(throwable.javaClass.simpleName)
                    val msg = throwable.message?.trim()
                    if (!msg.isNullOrEmpty()) {
                        append(": ")
                        append(msg)
                    }
                }.take(240)
                val stackTrace = buildString {
                    append("Thread: ").append(thread.name).append('\n')
                    append(Log.getStackTraceString(throwable))
                }.take(MAX_DETAIL_CHARS)
                val occurredAt = Instant.now().toString()
                getPrefs(appContext).edit()
                    .putString(KEY_PENDING_CRASH_REASON, reason)
                    .putString(KEY_PENDING_CRASH_DETAIL, stackTrace)
                    .putString(KEY_PENDING_CRASH_OCCURRED_AT, occurredAt)
                    .commit()
            } catch (e: Throwable) {
                Log.e(TAG, "Failed to persist uncaught exception", e)
            } finally {
                previousHandler?.uncaughtException(thread, throwable)
            }
        }
    }

    fun flushPendingReports(context: Context) {
        val appContext = context.applicationContext
        ioExecutor.execute {
            try {
                val configStore = ConfigStore(appContext)
                if (!configStore.hasAuthenticatedSession()) return@execute
                val origin = configStore.serverOrigin.trimEnd('/')
                val cookie = configStore.sessionCookieValue

                flushPendingCrash(appContext, origin, cookie)
                flushHistoricalExitReasons(appContext, origin, cookie)
            } catch (e: Throwable) {
                Log.w(TAG, "Error flushing pending diagnostics", e)
            }
        }
    }

    fun reportTaskRemoved(context: Context) {
        val appContext = context.applicationContext
        ioExecutor.execute {
            try {
                val configStore = ConfigStore(appContext)
                if (!configStore.hasAuthenticatedSession()) return@execute
                val origin = configStore.serverOrigin.trimEnd('/')
                val cookie = configStore.sessionCookieValue
                postDiagnostic(
                    context = appContext,
                    origin = origin,
                    cookie = cookie,
                    eventType = "android_task_removed",
                    severity = "warning",
                    reason = "USER_SWIPED_APP_FROM_RECENTS",
                    detail = "User swiped the app away from the Android Recents switcher.",
                    occurredAt = Instant.now().toString()
                )
            } catch (e: Throwable) {
                Log.w(TAG, "Failed to report task removed", e)
            }
        }
    }

    private fun flushPendingCrash(context: Context, origin: String, cookie: String) {
        val prefs = getPrefs(context)
        val detail = prefs.getString(KEY_PENDING_CRASH_DETAIL, null) ?: return
        val reason = prefs.getString(KEY_PENDING_CRASH_REASON, "UNCAUGHT_EXCEPTION").orEmpty()
        val occurredAt = prefs.getString(KEY_PENDING_CRASH_OCCURRED_AT, null) ?: Instant.now().toString()

        val accepted = postDiagnostic(
            context = context,
            origin = origin,
            cookie = cookie,
            eventType = "android_crash",
            severity = "error",
            reason = reason.ifBlank { "UNCAUGHT_EXCEPTION" },
            detail = detail.take(MAX_DETAIL_CHARS),
            occurredAt = occurredAt
        )
        if (accepted) {
            prefs.edit()
                .remove(KEY_PENDING_CRASH_REASON)
                .remove(KEY_PENDING_CRASH_DETAIL)
                .remove(KEY_PENDING_CRASH_OCCURRED_AT)
                .apply()
        }
    }

    private fun flushHistoricalExitReasons(context: Context, origin: String, cookie: String) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        val activityManager = context.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
            ?: return
        val prefs = getPrefs(context)
        val lastReportedTs = prefs.getLong(KEY_LAST_EXIT_TIMESTAMP, 0L)

        val reasons = try {
            activityManager.getHistoricalProcessExitReasons(context.packageName, 0, 5)
        } catch (e: Throwable) {
            Log.w(TAG, "Unable to query historical process exit reasons", e)
            return
        }

        val unseen = reasons
            .filter { it.timestamp > lastReportedTs }
            .sortedBy { it.timestamp }

        var newestReportedTs = lastReportedTs
        for (info in unseen) {
            val reasonName = mapExitReasonName(info.reason)
            val severity = mapExitReasonSeverity(info.reason)
            val detailText = buildString {
                append("reason=").append(reasonName)
                append(" status=").append(info.status)
                append(" importance=").append(info.importance)
                if (info.pss > 0L) append(" pssKb=").append(info.pss)
                if (info.rss > 0L) append(" rssKb=").append(info.rss)
                val desc = info.description?.trim()
                if (!desc.isNullOrEmpty()) {
                    append('\n').append("description=").append(desc)
                }
            }.take(MAX_DETAIL_CHARS)

            val occurredAt = try {
                Instant.ofEpochMilli(info.timestamp).toString()
            } catch (_: Throwable) {
                Instant.now().toString()
            }

            val accepted = postDiagnostic(
                context = context,
                origin = origin,
                cookie = cookie,
                eventType = "android_exit_reason",
                severity = severity,
                reason = reasonName,
                detail = detailText,
                occurredAt = occurredAt
            )
            if (accepted && info.timestamp > newestReportedTs) {
                newestReportedTs = info.timestamp
                prefs.edit().putLong(KEY_LAST_EXIT_TIMESTAMP, newestReportedTs).apply()
            }
        }
    }

    private fun mapExitReasonName(reason: Int): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return "REASON_UNKNOWN($reason)"
        return when (reason) {
            ApplicationExitInfo.REASON_EXIT_SELF -> "REASON_EXIT_SELF"
            ApplicationExitInfo.REASON_SIGNALED -> "REASON_SIGNALED"
            ApplicationExitInfo.REASON_LOW_MEMORY -> "REASON_LOW_MEMORY"
            ApplicationExitInfo.REASON_CRASH -> "REASON_CRASH"
            ApplicationExitInfo.REASON_CRASH_NATIVE -> "REASON_CRASH_NATIVE"
            ApplicationExitInfo.REASON_ANR -> "REASON_ANR"
            ApplicationExitInfo.REASON_INITIALIZATION_FAILURE -> "REASON_INITIALIZATION_FAILURE"
            ApplicationExitInfo.REASON_PERMISSION_CHANGE -> "REASON_PERMISSION_CHANGE"
            ApplicationExitInfo.REASON_EXCESSIVE_RESOURCE_USAGE -> "REASON_EXCESSIVE_RESOURCE_USAGE"
            ApplicationExitInfo.REASON_USER_REQUESTED -> "REASON_USER_REQUESTED"
            ApplicationExitInfo.REASON_USER_STOPPED -> "REASON_USER_STOPPED"
            ApplicationExitInfo.REASON_DEPENDENCY_DIED -> "REASON_DEPENDENCY_DIED"
            ApplicationExitInfo.REASON_OTHER -> "REASON_OTHER"
            else -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                    when (reason) {
                        ApplicationExitInfo.REASON_FREEZER -> "REASON_FREEZER"
                        ApplicationExitInfo.REASON_PACKAGE_STATE_CHANGE -> "REASON_PACKAGE_STATE_CHANGE"
                        ApplicationExitInfo.REASON_PACKAGE_UPDATED -> "REASON_PACKAGE_UPDATED"
                        else -> "REASON_UNKNOWN($reason)"
                    }
                } else {
                    "REASON_UNKNOWN($reason)"
                }
            }
        }
    }

    private fun mapExitReasonSeverity(reason: Int): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return "warning"
        return when (reason) {
            ApplicationExitInfo.REASON_CRASH,
            ApplicationExitInfo.REASON_CRASH_NATIVE,
            ApplicationExitInfo.REASON_ANR,
            ApplicationExitInfo.REASON_SIGNALED,
            ApplicationExitInfo.REASON_LOW_MEMORY,
            ApplicationExitInfo.REASON_INITIALIZATION_FAILURE,
            ApplicationExitInfo.REASON_EXCESSIVE_RESOURCE_USAGE -> "error"
            else -> "warning"
        }
    }

    private fun postDiagnostic(
        context: Context,
        origin: String,
        cookie: String,
        eventType: String,
        severity: String,
        reason: String,
        detail: String,
        occurredAt: String
    ): Boolean {
        val bodyJson = JSONObject()
            .put("eventType", eventType)
            .put("severity", severity)
            .put("reason", reason.take(240))
            .put("detail", detail.take(MAX_DETAIL_CHARS))
            .put("device", buildDeviceLabel(context))
            .put("appVersion", resolveAppVersion(context))
            .put("osVersion", "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})")
            .put("occurredAt", occurredAt)

        val request = Request.Builder()
            .url("$origin/api/user/app-diagnostics")
            .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")
            .post(bodyJson.toString().toRequestBody(jsonMediaType))
            .build()

        return try {
            httpClient.newCall(request).execute().use { response ->
                if (!response.isSuccessful) {
                    Log.w(TAG, "Diagnostic upload rejected ($eventType): HTTP ${response.code}")
                }
                response.isSuccessful
            }
        } catch (e: Throwable) {
            Log.w(TAG, "Diagnostic upload failed ($eventType)", e)
            false
        }
    }

    internal fun buildDeviceLabel(context: Context): String {
        val manufacturer = Build.MANUFACTURER.orEmpty().trim()
        val model = Build.MODEL.orEmpty().trim()
        val combined = listOf(manufacturer, model).filter { it.isNotEmpty() }.joinToString(" ")
        val base = if (combined.isNotEmpty()) "$combined (Android App)" else "Android App"
        val installId = ConfigStore(context.applicationContext).getOrCreateInstallId()
        return "$base · $installId"
    }

    internal fun resolveAppVersion(context: Context): String {
        return try {
            val pkgInfo = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                context.packageManager.getPackageInfo(
                    context.packageName,
                    android.content.pm.PackageManager.PackageInfoFlags.of(0)
                )
            } else {
                @Suppress("DEPRECATION")
                context.packageManager.getPackageInfo(context.packageName, 0)
            }
            val versionName = pkgInfo.versionName ?: "unknown"
            val versionCode = PackageInfoCompat.getLongVersionCode(pkgInfo)
            "$versionName ($versionCode)"
        } catch (_: Throwable) {
            "unknown"
        }
    }

    private fun getPrefs(context: Context): SharedPreferences =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
}
