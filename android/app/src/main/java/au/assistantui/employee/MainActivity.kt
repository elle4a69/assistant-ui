package au.assistantui.employee

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.util.Log
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.content.pm.PackageInfoCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : AppCompatActivity() {

    private lateinit var configStore: ConfigStore
    private lateinit var readinessSheet: ReadinessSheet

    private lateinit var rootFrame: FrameLayout
    private lateinit var setupScrollView: ScrollView
    private lateinit var webContainer: FrameLayout
    private lateinit var webView: WebView
    private lateinit var offlineBanner: LinearLayout
    private lateinit var offlineBannerText: TextView
    private lateinit var updateBanner: LinearLayout
    private lateinit var updateBannerText: TextView
    private lateinit var updateBannerErrorText: TextView
    private lateinit var updateBannerButton: Button

    private lateinit var serverUrlInput: EditText
    private lateinit var usernameInput: EditText
    private lateinit var passwordInput: EditText
    private lateinit var setupErrorBanner: TextView
    private lateinit var loginButton: Button
    private lateinit var loginProgress: ProgressBar

    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val updateExecutor = Executors.newSingleThreadExecutor()
    private val updateInProgress = AtomicBoolean(false)

    private val authHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(12, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private val updateDownloadClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .followRedirects(true)
        .followSslRedirects(true)
        .build()

    private var pendingWebRtcMicRequest: PermissionRequest? = null
    private var pendingFileChooserCallback: ValueCallback<Array<Uri>>? = null
    private var pendingDeepLinkPath: String? = null
    private var pendingUpdateAfterInstallPermission: AppUpdateInfo? = null

    private val generalPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) {
        readinessSheet.refreshIfShowing()
    }

    private val unknownSourcesLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) {
        val pending = pendingUpdateAfterInstallPermission
        pendingUpdateAfterInstallPermission = null
        if (pending != null) {
            if (packageManager.canRequestPackageInstalls()) {
                downloadAndInstallUpdate(pending)
            } else {
                showUpdateError(pending, "Allow 'Install unknown apps' to install this update.")
            }
        }
    }

    private val webRtcMicPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        val req = pendingWebRtcMicRequest
        pendingWebRtcMicRequest = null
        if (req != null) {
            val originMatches = OriginValidator.matchesConfiguredOrigin(
                req.origin?.toString(),
                configStore.serverOrigin
            )
            if (granted && originMatches && req.resources.contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) {
                req.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
            } else {
                req.deny()
            }
        }
        readinessSheet.refreshIfShowing()
    }

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val callback = pendingFileChooserCallback
        pendingFileChooserCallback = null
        if (callback == null) return@registerForActivityResult

        if (!configStore.hasAuthenticatedSession() ||
            !OriginValidator.matchesConfiguredOrigin(webView.url, configStore.serverOrigin)
        ) {
            callback.onReceiveValue(null)
            return@registerForActivityResult
        }

        val data = result.data
        val uris: Array<Uri>? = if (result.resultCode == RESULT_OK && data != null) {
            val clipData = data.clipData
            if (clipData != null) {
                val collected = mutableListOf<Uri>()
                for (i in 0 until clipData.itemCount) {
                    clipData.getItemAt(i)?.uri?.let { collected.add(it) }
                }
                if (collected.isNotEmpty()) collected.toTypedArray() else null
            } else {
                WebChromeClient.FileChooserParams.parseResult(result.resultCode, data)
            }
        } else {
            null
        }
        callback.onReceiveValue(uris)
    }

    private val serviceBroadcastReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                UserEventForegroundService.ACTION_WEBVIEW_RELOAD -> {
                    if (configStore.hasAuthenticatedSession()) {
                        webView.clearCache(true)
                        val currentUrl = webView.url
                        if (!currentUrl.isNullOrBlank() &&
                            OriginValidator.matchesConfiguredOrigin(currentUrl, configStore.serverOrigin)
                        ) {
                            webView.reload()
                        } else {
                            loadUserPath("/bookings")
                        }
                    }
                }
                UserEventForegroundService.ACTION_AUTH_REVOKED -> {
                    val reason = intent.getStringExtra(UserEventForegroundService.EXTRA_REASON)
                        ?: "Session expired. Please sign in again."
                    performLocalLogoutCleanup(reason)
                }
                UserEventForegroundService.ACTION_SSE_BRIDGE_EVENT -> {
                    val eventType = intent.getStringExtra(UserEventForegroundService.EXTRA_EVENT_TYPE)
                        .orEmpty()
                    readinessSheet.refreshIfShowing()
                    refreshUpdateBanner()
                    if (eventType.isNotEmpty() && webContainer.visibility == View.VISIBLE) {
                        val safeEvent = JSONObject.quote(eventType)
                        webView.evaluateJavascript(
                            "window.dispatchEvent(new CustomEvent('user-native-sse', { detail: { type: $safeEvent } }));",
                            null
                        )
                    }
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AppDiagnosticsReporter.flushPendingReports(applicationContext)
        configStore = ConfigStore(this)
        AlarmEngine.getInstance(this).recoverStaleVolumeIfNeeded()

        readinessSheet = ReadinessSheet(
            activity = this,
            configStore = configStore,
            onRequestPermission = { perm -> generalPermissionLauncher.launch(perm) },
            onSwitchServerOrLogout = {
                if (configStore.canLogout) {
                    executeLogoutAndShowSetup("Signed out.")
                } else {
                    // Keep session and foreground service active; send app cleanly to background.
                    moveTaskToBack(true)
                }
            },
            onTriggerAppUpdate = { startAppUpdateFlow() }
        )

        buildUiHierarchy()
        registerServiceReceivers()
        setupBackNavigation()

        consumeIncomingIntent(intent, isInitialCreate = true)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        consumeIncomingIntent(intent, isInitialCreate = false)
    }

    override fun onResume() {
        super.onResume()
        readinessSheet.refreshIfShowing()
        refreshUpdateBanner()
        try {
            CookieManager.getInstance().flush()
        } catch (_: Exception) {
        }

        if (configStore.hasAuthenticatedSession()) {
            startMonitorSafely()
            if (configStore.voiceTriggerEnabled) {
                try {
                    UserEventForegroundService.refreshVoiceTrigger(this)
                } catch (t: Throwable) {
                    Log.w(TAG, "Unable to refresh voice trigger FGS from onResume", t)
                }
            }
            verifySessionAndBuildIdAsync()
        }
    }

    override fun onDestroy() {
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        pendingWebRtcMicRequest?.deny()
        pendingWebRtcMicRequest = null
        pendingFileChooserCallback?.onReceiveValue(null)
        pendingFileChooserCallback = null
        readinessSheet.dismiss()
        try {
            unregisterReceiver(serviceBroadcastReceiver)
        } catch (_: Exception) {
        }
        webView.destroy()
        super.onDestroy()
    }

    private fun consumeIncomingIntent(incoming: Intent?, isInitialCreate: Boolean) {
        val ackJson = incoming?.getStringExtra(EXTRA_ACK_ENVELOPE_JSON)
        if (!ackJson.isNullOrBlank()) {
            val env = try {
                DeclarativeAlertEnvelope.fromJsonString(ackJson)
            } catch (_: Exception) {
                configStore.activeAlertEnvelope
            }
            AlarmEngine.getInstance(this).acknowledgeAlert(env, postAckEndpoint = true)
        }

        val deepLink = incoming?.getStringExtra(EXTRA_DEEP_LINK_PATH)
            ?.trim()
            ?.takeIf { it.startsWith("/") }
        val triggerAppUpdate = incoming?.getBooleanExtra(EXTRA_TRIGGER_APP_UPDATE, false) == true
        if (triggerAppUpdate) {
            incoming?.removeExtra(EXTRA_TRIGGER_APP_UPDATE)
        }

        if (configStore.hasAuthenticatedSession()) {
            syncConfigStoreCookieIntoWebView(configStore.serverOrigin, configStore.sessionCookieValue)
            showWebWorkspace()
            startMonitorSafely()
            loadUserPath(deepLink ?: if (isInitialCreate) "/bookings" else null)
            refreshUpdateBanner()
            if (triggerAppUpdate) {
                startAppUpdateFlow()
            }
        } else {
            pendingDeepLinkPath = deepLink
            showSetupView(null)
        }
    }

    private fun buildUiHierarchy() {
        rootFrame = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0F172A"))
        }

        setupScrollView = buildSetupSurface()
        webContainer = buildWebSurface()

        rootFrame.addView(
            webContainer,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )
        rootFrame.addView(
            setupScrollView,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )

        setContentView(rootFrame)
    }

    private fun buildSetupSurface(): ScrollView {
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(Color.parseColor("#0F172A"))
        }

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(48), dp(24), dp(36))
        }

        val title = TextView(this).apply {
            text = "Assistant User"
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 24f)
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
        }
        container.addView(title)

        val subtitle = TextView(this).apply {
            text = "Sign in once to connect live bookings, arrivals, anonymized voice calls, and 100%-volume hardware alerts."
            setTextColor(Color.parseColor("#94A3B8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            gravity = Gravity.CENTER
            setPadding(0, dp(8), 0, dp(24))
        }
        container.addView(subtitle)

        setupErrorBanner = TextView(this).apply {
            visibility = View.GONE
            setTextColor(Color.parseColor("#FECACA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setPadding(dp(14), dp(12), dp(14), dp(12))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#450A0A"))
                setStroke(dp(1), Color.parseColor("#DC2626"))
            }
        }
        container.addView(
            setupErrorBanner,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(16) }
        )

        container.addView(buildFieldLabel("Server URL (HTTPS)"))
        serverUrlInput = buildStyledInput(
            hintText = "https://your-server.fly.dev",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        ).apply {
            setText(configStore.serverOrigin.ifEmpty { "https://tori.passistant.biz" })
        }
        container.addView(
            serverUrlInput,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        )

        container.addView(buildFieldLabel("Username"))
        usernameInput = buildStyledInput(
            hintText = "user",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
        ).apply {
            setText(configStore.userUsername.ifEmpty { "user" })
        }
        container.addView(
            usernameInput,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        )

        container.addView(buildFieldLabel("Password"))
        passwordInput = buildStyledInput(
            hintText = "Enter password",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        )
        container.addView(
            passwordInput,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(20) }
        )

        loginProgress = ProgressBar(this).apply {
            visibility = View.GONE
        }
        container.addView(
            loginProgress,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(12) }
        )

        loginButton = Button(this).apply {
            text = "Sign In & Connect"
            isAllCaps = false
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(18), dp(14), dp(18), dp(14))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#0D9488"))
            }
            setOnClickListener { attemptNativeLogin() }
        }
        container.addView(
            loginButton,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(12) }
        )

        val readinessBtn = Button(this).apply {
            text = "Device Readiness & Permissions"
            isAllCaps = false
            setTextColor(Color.parseColor("#E2E8F0"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setPadding(dp(16), dp(12), dp(16), dp(12))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#1E293B"))
                setStroke(dp(1), Color.parseColor("#334155"))
            }
            setOnClickListener { readinessSheet.show() }
        }
        container.addView(
            readinessBtn,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )

        scroll.addView(container)
        return scroll
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildWebSurface(): FrameLayout {
        val frame = FrameLayout(this).apply {
            visibility = View.GONE
            setBackgroundColor(Color.parseColor("#0F172A"))
        }

        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0F172A"))
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                cacheMode = WebSettings.LOAD_DEFAULT
                mediaPlaybackRequiresUserGesture = false
                allowFileAccess = false
                allowContentAccess = true
                setSupportMultipleWindows(false)
            }

            val cookieManager = CookieManager.getInstance()
            cookieManager.setAcceptCookie(true)
            cookieManager.setAcceptThirdPartyCookies(this, false)

            val jsBridge = UserJsBridge(
                context = this@MainActivity,
                configStore = configStore,
                currentWebViewUrlProvider = { this.url },
                onOpenDeviceReadiness = {
                    mainHandler.post { readinessSheet.show() }
                },
                onLogoutRequested = {
                    mainHandler.post {
                        if (configStore.canLogout) {
                            performLocalLogoutCleanup("Signed out.")
                        } else {
                            // Keep session and foreground service active; send app cleanly to background.
                            moveTaskToBack(true)
                        }
                    }
                },
                onSetKeepScreenOn = { enabled ->
                    runOnUiThread {
                        if (enabled) {
                            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                        } else {
                            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                        }
                    }
                }
            )
            addJavascriptInterface(jsBridge, "UserBridge")
            addJavascriptInterface(jsBridge, "EmployeeBridge")

            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?
                ): Boolean {
                    val targetUrl = request?.url?.toString() ?: return false
                    if (OriginValidator.matchesConfiguredOrigin(targetUrl, configStore.serverOrigin)) {
                        return false
                    }
                    return try {
                        startActivity(Intent(Intent.ACTION_VIEW, request.url))
                        true
                    } catch (_: Exception) {
                        true
                    }
                }

                override fun shouldInterceptRequest(
                    view: WebView?,
                    request: WebResourceRequest?
                ): WebResourceResponse? {
                    val reqUrl = request?.url?.toString()
                    val path = request?.url?.path.orEmpty()
                    if (OriginValidator.matchesConfiguredOrigin(reqUrl, configStore.serverOrigin)) {
                        if (path == "/api/auth/login") {
                            mainHandler.postDelayed({
                                reconcileWebCookieState(allowLogoutIfMissing = false)
                            }, 650L)
                        }
                    }
                    return super.shouldInterceptRequest(view, request)
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    if (OriginValidator.matchesConfiguredOrigin(url, configStore.serverOrigin)) {
                        reconcileWebCookieState(allowLogoutIfMissing = false)
                    }
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?
                ) {
                    super.onReceivedError(view, request, error)
                    if (request?.isForMainFrame == true) {
                        offlineBannerText.text =
                            "Unable to reach server (${error?.description ?: "network error"})."
                        offlineBanner.visibility = View.VISIBLE
                    }
                }
            }

            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest?) {
                    if (request == null) return
                    val originStr = request.origin?.toString()
                    if (!OriginValidator.matchesConfiguredOrigin(originStr, configStore.serverOrigin)) {
                        Log.w(TAG, "Denied WebRTC permission request from untrusted origin: $originStr")
                        request.deny()
                        return
                    }

                    val wantsAudio = request.resources.contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
                    if (!wantsAudio) {
                        request.deny()
                        return
                    }

                    val osMicGranted = ContextCompat.checkSelfPermission(
                        this@MainActivity,
                        Manifest.permission.RECORD_AUDIO
                    ) == PackageManager.PERMISSION_GRANTED

                    if (osMicGranted) {
                        request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                    } else {
                        pendingWebRtcMicRequest?.deny()
                        pendingWebRtcMicRequest = request
                        webRtcMicPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                    }
                }

                override fun onShowFileChooser(
                    webView: WebView?,
                    filePathCallback: ValueCallback<Array<Uri>>?,
                    fileChooserParams: FileChooserParams?
                ): Boolean {
                    if (!OriginValidator.matchesConfiguredOrigin(webView?.url, configStore.serverOrigin) ||
                        !configStore.hasAuthenticatedSession()
                    ) {
                        Log.w(TAG, "Denied file chooser request from untrusted or unauthenticated state")
                        filePathCallback?.onReceiveValue(null)
                        return true
                    }

                    pendingFileChooserCallback?.onReceiveValue(null)
                    pendingFileChooserCallback = filePathCallback

                    val baseIntent = fileChooserParams?.createIntent()
                        ?: Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE)
                    if (fileChooserParams?.mode == FileChooserParams.MODE_OPEN_MULTIPLE) {
                        baseIntent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
                    }
                    if (baseIntent.type.isNullOrBlank()) {
                        baseIntent.type = "image/*"
                    }

                    return try {
                        val chooser = Intent.createChooser(baseIntent, fileChooserParams?.title)
                        fileChooserLauncher.launch(chooser)
                        true
                    } catch (_: ActivityNotFoundException) {
                        pendingFileChooserCallback?.onReceiveValue(null)
                        pendingFileChooserCallback = null
                        true
                    } catch (_: SecurityException) {
                        pendingFileChooserCallback?.onReceiveValue(null)
                        pendingFileChooserCallback = null
                        true
                    }
                }
            }
        }

        val contentColumn = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }

        updateBanner = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(dp(14), dp(10), dp(14), dp(10))
            setBackgroundColor(Color.parseColor("#0F766E"))
        }

        val updateRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        updateBannerText = TextView(this).apply {
            text = "Update available"
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            typeface = Typeface.DEFAULT_BOLD
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                .apply { rightMargin = dp(10) }
        }
        updateRow.addView(updateBannerText)

        updateBannerButton = Button(this).apply {
            text = "Update"
            isAllCaps = false
            setTextColor(Color.parseColor("#0F172A"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(14), dp(6), dp(14), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(8).toFloat()
                setColor(Color.WHITE)
            }
            setOnClickListener { startAppUpdateFlow() }
        }
        updateRow.addView(updateBannerButton)
        updateBanner.addView(updateRow)

        updateBannerErrorText = TextView(this).apply {
            visibility = View.GONE
            setTextColor(Color.parseColor("#FECACA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setPadding(0, dp(4), 0, 0)
        }
        updateBanner.addView(updateBannerErrorText)

        contentColumn.addView(
            updateBanner,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )

        contentColumn.addView(
            webView,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        )

        frame.addView(
            contentColumn,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )

        offlineBanner = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(dp(16), dp(14), dp(16), dp(14))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#1E293B"))
                setStroke(dp(1), Color.parseColor("#DC2626"))
            }
        }

        offlineBannerText = TextView(this).apply {
            text = "Connection interrupted."
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setPadding(0, 0, 0, dp(10))
        }
        offlineBanner.addView(offlineBannerText)

        val bannerActions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
        }

        val retryBtn = Button(this).apply {
            text = "Retry"
            isAllCaps = false
            setTextColor(Color.WHITE)
            background = GradientDrawable().apply {
                cornerRadius = dp(8).toFloat()
                setColor(Color.parseColor("#0D9488"))
            }
            setOnClickListener {
                offlineBanner.visibility = View.GONE
                webView.reload()
            }
        }
        bannerActions.addView(
            retryBtn,
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                .apply { rightMargin = dp(8) }
        )

        val setupBtn = Button(this).apply {
            text = "Device Setup"
            isAllCaps = false
            setTextColor(Color.WHITE)
            background = GradientDrawable().apply {
                cornerRadius = dp(8).toFloat()
                setColor(Color.parseColor("#334155"))
            }
            setOnClickListener { readinessSheet.show() }
        }
        bannerActions.addView(
            setupBtn,
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        )

        offlineBanner.addView(bannerActions)

        frame.addView(
            offlineBanner,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply {
                gravity = Gravity.BOTTOM
                setMargins(dp(14), dp(14), dp(14), dp(14))
            }
        )

        return frame
    }

    private fun attemptNativeLogin() {
        val rawOrigin = serverUrlInput.text?.toString().orEmpty()
        val username = usernameInput.text?.toString()?.trim().orEmpty()
        val password = passwordInput.text?.toString().orEmpty()

        val originValidation = OriginValidator.validateServerOrigin(rawOrigin)
        if (originValidation is OriginValidationResult.Invalid) {
            showSetupError(originValidation.reason)
            return
        }
        val canonicalOrigin = (originValidation as OriginValidationResult.Valid).origin.canonicalUrl

        if (username.isEmpty() || password.isEmpty()) {
            showSetupError("Username and password are required.")
            return
        }

        setupErrorBanner.visibility = View.GONE
        loginButton.isEnabled = false
        loginProgress.visibility = View.VISIBLE

        ioExecutor.execute {
            try {
                val deviceLabel = AppDiagnosticsReporter.buildDeviceLabel(applicationContext)
                val appVersion = AppDiagnosticsReporter.resolveAppVersion(applicationContext)
                val osVersion = "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})"
                val installId = configStore.getOrCreateInstallId()

                val loginPayload = JSONObject()
                    .put("username", username)
                    .put("password", password)
                    .put("device", deviceLabel)
                    .put("appVersion", appVersion)
                    .put("osVersion", osVersion)
                    .put("installId", installId)
                    .toString()

                val loginReq = Request.Builder()
                    .url("$canonicalOrigin/api/auth/login")
                    .header("Accept", "application/json")
                    .post(loginPayload.toRequestBody("application/json; charset=utf-8".toMediaType()))
                    .build()

                var extractedSessionToken = ""
                var loginRole = ""
                var loginCanLogout = false
                val setCookieHeaders = mutableListOf<String>()

                authHttpClient.newCall(loginReq).execute().use { resp ->
                    val rawBody = resp.body?.string().orEmpty()
                    if (!resp.isSuccessful) {
                        val detail = parseErrorDetail(rawBody)
                            ?: "Sign-in failed (HTTP ${resp.code})."
                        postLoginError(detail)
                        return@execute
                    }
                    val bodyJson = JSONObject(rawBody.ifBlank { "{}" })
                    if (!bodyJson.optBoolean("authenticated", false)) {
                        postLoginError("Server rejected login credentials.")
                        return@execute
                    }

                    loginRole = bodyJson.optString("role", "").trim().lowercase()
                    loginCanLogout = bodyJson.optBoolean("canLogout", loginRole == "admin")
                    val cookies = resp.headers("Set-Cookie")
                    setCookieHeaders.addAll(cookies)
                    extractedSessionToken = extractSessionCookieValueFromSetCookieHeaders(cookies)
                }

                if (extractedSessionToken.isEmpty()) {
                    postLoginError("Server response did not include an ${ConfigStore.AUTH_COOKIE_NAME} session cookie.")
                    return@execute
                }

                // Verify user / admin access against /api/user/app-config (fail-closed)
                val appConfigReq = Request.Builder()
                    .url("$canonicalOrigin/api/user/app-config")
                    .header("Accept", "application/json")
                    .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$extractedSessionToken")
                    .get()
                    .build()

                var initialConfigJson: JSONObject? = null
                authHttpClient.newCall(appConfigReq).execute().use { cfgResp ->
                    val cfgBody = cfgResp.body?.string().orEmpty()
                    if (!cfgResp.isSuccessful) {
                        val detail = parseErrorDetail(cfgBody)
                            ?: "User workspace access rejected (HTTP ${cfgResp.code})."
                        postLoginError(detail)
                        return@execute
                    }
                    if (cfgBody.isNotBlank()) {
                        initialConfigJson = JSONObject(cfgBody)
                    }
                }

                configStore.serverOrigin = canonicalOrigin
                configStore.userUsername = username
                configStore.sessionCookieValue = extractedSessionToken
                configStore.authRole = loginRole
                configStore.canLogout = loginCanLogout
                initialConfigJson?.let { configStore.syncFromAppConfigJson(it) }

                mainHandler.post {
                    loginButton.isEnabled = true
                    loginProgress.visibility = View.GONE
                    passwordInput.setText("")

                    syncSetCookiesIntoWebView(canonicalOrigin, setCookieHeaders, extractedSessionToken)
                    showWebWorkspace()
                    startMonitorSafely()

                    val targetPath = pendingDeepLinkPath ?: "/bookings"
                    pendingDeepLinkPath = null
                    loadUserPath(targetPath)

                    val status = UserJsBridge.buildReadinessStatusJson(this, configStore)
                    if (!status.optBoolean("allReady", false) && !configStore.firstReadinessPromptShown) {
                        configStore.firstReadinessPromptShown = true
                        readinessSheet.show()
                    }
                }
            } catch (t: Throwable) {
                Log.e(TAG, "Native user login failed", t)
                postLoginError("Connection failed: ${t.message ?: "Unable to reach server."}")
            }
        }
    }

    private fun postLoginError(message: String) {
        mainHandler.post {
            loginButton.isEnabled = true
            loginProgress.visibility = View.GONE
            showSetupError(message)
        }
    }

    private fun showSetupError(message: String) {
        setupErrorBanner.text = message
        setupErrorBanner.visibility = View.VISIBLE
    }

    private fun syncSetCookiesIntoWebView(
        origin: String,
        setCookieHeaders: List<String>,
        sessionValue: String
    ) {
        val cm = CookieManager.getInstance()
        cm.setAcceptCookie(true)
        if (setCookieHeaders.isNotEmpty()) {
            for (header in setCookieHeaders) {
                cm.setCookie(origin, header)
            }
        } else {
            val secureAttr = if (origin.startsWith("https://")) "; Secure" else ""
            cm.setCookie(
                origin,
                "${ConfigStore.AUTH_COOKIE_NAME}=$sessionValue; Path=/; HttpOnly; SameSite=Lax$secureAttr"
            )
        }
        cm.flush()
    }

    private fun syncConfigStoreCookieIntoWebView(origin: String, sessionValue: String) {
        if (origin.isEmpty() || sessionValue.isEmpty()) return
        val cm = CookieManager.getInstance()
        val existing = extractCookieFromCookieHeader(cm.getCookie(origin), ConfigStore.AUTH_COOKIE_NAME)
        if (existing != sessionValue) {
            val secureAttr = if (origin.startsWith("https://")) "; Secure" else ""
            cm.setCookie(
                origin,
                "${ConfigStore.AUTH_COOKIE_NAME}=$sessionValue; Path=/; HttpOnly; SameSite=Lax$secureAttr"
            )
            cm.flush()
        }
    }

    private fun reconcileWebCookieState(allowLogoutIfMissing: Boolean) {
        val origin = configStore.serverOrigin
        if (origin.isEmpty()) return
        val cookieHeader = CookieManager.getInstance().getCookie(origin)
        val webToken = extractCookieFromCookieHeader(cookieHeader, ConfigStore.AUTH_COOKIE_NAME)

        if (webToken.isNotEmpty() && webToken != configStore.sessionCookieValue) {
            configStore.sessionCookieValue = webToken
            CookieManager.getInstance().flush()
            startMonitorSafely()
            verifySessionAndBuildIdAsync()
        } else if (webToken.isEmpty() && allowLogoutIfMissing && configStore.hasAuthenticatedSession()) {
            performLocalLogoutCleanup("Signed out from User Workspace.")
        }
    }

    private fun verifySessionAndBuildIdAsync() {
        val origin = configStore.serverOrigin
        val cookie = configStore.sessionCookieValue
        if (origin.isEmpty() || cookie.isEmpty()) return

        ioExecutor.execute {
            val statusReq = Request.Builder()
                .url("$origin/api/auth/status")
                .header("Accept", "application/json")
                .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")
                .get()
                .build()
            try {
                authHttpClient.newCall(statusReq).execute().use { resp ->
                    if (resp.isSuccessful) {
                        val rawStatus = resp.body?.string().orEmpty()
                        if (rawStatus.isNotBlank()) {
                            val statusJson = JSONObject(rawStatus)
                            if (statusJson.optBoolean("authenticated", false)) {
                                val role = statusJson.optString("role", "").trim().lowercase()
                                if (role.isNotEmpty()) {
                                    configStore.authRole = role
                                }
                                if (statusJson.has("canLogout") && !statusJson.isNull("canLogout")) {
                                    configStore.canLogout = statusJson.optBoolean("canLogout", false)
                                }
                                mainHandler.post { readinessSheet.refreshIfShowing() }
                            }
                        }
                    }
                }
            } catch (_: Throwable) {
            }

            val req = Request.Builder()
                .url("$origin/api/user/app-config")
                .header("Accept", "application/json")
                .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")
                .get()
                .build()
            try {
                authHttpClient.newCall(req).execute().use { resp ->
                    if (resp.code == 401 || resp.code == 403) {
                        mainHandler.post {
                            performLocalLogoutCleanup("Session expired or revoked (HTTP ${resp.code}).")
                        }
                        return@execute
                    }
                    if (!resp.isSuccessful) return@execute
                    val raw = resp.body?.string().orEmpty()
                    if (raw.isBlank()) return@execute
                    val sync = configStore.syncFromAppConfigJson(JSONObject(raw))
                    mainHandler.post {
                        refreshUpdateBanner()
                        if (sync.frontendBuildChanged) {
                            webView.clearCache(true)
                            webView.reload()
                        }
                    }
                }
            } catch (_: Throwable) {
            }
        }
    }

    private fun executeLogoutAndShowSetup(message: String?) {
        pendingFileChooserCallback?.onReceiveValue(null)
        pendingFileChooserCallback = null
        val origin = configStore.serverOrigin
        val cookie = configStore.sessionCookieValue
        if (origin.isNotEmpty() && cookie.isNotEmpty()) {
            val logoutBody = JSONObject()
                .put("device", AppDiagnosticsReporter.buildDeviceLabel(applicationContext))
                .put("appVersion", AppDiagnosticsReporter.resolveAppVersion(applicationContext))
                .put("osVersion", "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})")
                .put("installId", configStore.getOrCreateInstallId())
                .toString()
            ioExecutor.execute {
                try {
                    val req = Request.Builder()
                        .url("$origin/api/auth/logout")
                        .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")
                        .post(logoutBody.toRequestBody("application/json; charset=utf-8".toMediaType()))
                        .build()
                    authHttpClient.newCall(req).execute().close()
                } catch (_: Throwable) {
                }
            }
        }
        performLocalLogoutCleanup(message)
    }

    private fun performLocalLogoutCleanup(message: String?) {
        configStore.clearSession()
        AlarmEngine.getInstance(this).silence("*")
        UserEventForegroundService.stop(this)

        try {
            val cm = CookieManager.getInstance()
            cm.removeAllCookies(null)
            cm.flush()
        } catch (_: Exception) {
        }

        webView.loadUrl("about:blank")
        showSetupView(message)
    }

    private fun showWebWorkspace() {
        setupScrollView.visibility = View.GONE
        offlineBanner.visibility = View.GONE
        webContainer.visibility = View.VISIBLE
    }

    private fun showSetupView(reason: String?) {
        webContainer.visibility = View.GONE
        setupScrollView.visibility = View.VISIBLE
        serverUrlInput.setText(configStore.serverOrigin)
        if (configStore.userUsername.isNotEmpty()) {
            usernameInput.setText(configStore.userUsername)
        }
        if (!reason.isNullOrBlank()) {
            showSetupError(reason)
        } else {
            setupErrorBanner.visibility = View.GONE
        }
    }

    private fun loadUserPath(path: String?) {
        val origin = configStore.serverOrigin
        if (origin.isEmpty() || path == null) return
        val safePath = if (path.startsWith("/")) path else "/$path"
        offlineBanner.visibility = View.GONE
        webView.loadUrl("$origin$safePath")
    }

    private fun startMonitorSafely() {
        try {
            UserEventForegroundService.startOrReconnect(this)
        } catch (t: Throwable) {
            Log.e(TAG, "Unable to start UserEventForegroundService", t)
        }
    }

    private fun registerServiceReceivers() {
        val filter = IntentFilter().apply {
            addAction(UserEventForegroundService.ACTION_WEBVIEW_RELOAD)
            addAction(UserEventForegroundService.ACTION_AUTH_REVOKED)
            addAction(UserEventForegroundService.ACTION_SSE_BRIDGE_EVENT)
        }
        ContextCompat.registerReceiver(
            this,
            serviceBroadcastReceiver,
            filter,
            ContextCompat.RECEIVER_NOT_EXPORTED
        )
    }

    private fun setupBackNavigation() {
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (webContainer.visibility == View.VISIBLE && webView.canGoBack()) {
                    webView.goBack()
                } else {
                    moveTaskToBack(true)
                }
            }
        })
    }

    private fun buildFieldLabel(label: String): TextView {
        return TextView(this).apply {
            text = label
            setTextColor(Color.parseColor("#CBD5E1"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(0, 0, 0, dp(6))
        }
    }

    private fun buildStyledInput(hintText: String, inputType: Int): EditText {
        return EditText(this).apply {
            hint = hintText
            setHintTextColor(Color.parseColor("#64748B"))
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            this.inputType = inputType
            setSingleLine(true)
            setPadding(dp(14), dp(12), dp(14), dp(12))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#1E293B"))
                setStroke(dp(1), Color.parseColor("#334155"))
            }
        }
    }

    private fun getInstalledVersionCode(): Long {
        return try {
            val pkgInfo = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                packageManager.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(packageName, 0)
            }
            PackageInfoCompat.getLongVersionCode(pkgInfo)
        } catch (_: Throwable) {
            0L
        }
    }

    private fun refreshUpdateBanner() {
        if (!::updateBanner.isInitialized) return
        if (updateInProgress.get()) return
        val installedCode = getInstalledVersionCode()
        val info = if (installedCode > 0L) {
            configStore.getAvailableAppUpdate(installedCode)
        } else {
            null
        }
        if (info == null) {
            updateBanner.visibility = View.GONE
            updateBannerErrorText.visibility = View.GONE
            return
        }
        updateBannerText.text = "Update v${info.versionName} available"
        updateBannerButton.text = "Update"
        updateBannerButton.isEnabled = true
        updateBannerErrorText.visibility = View.GONE
        updateBanner.visibility = View.VISIBLE
    }

    private fun startAppUpdateFlow() {
        val installedCode = getInstalledVersionCode()
        val info = if (installedCode > 0L) {
            configStore.getAvailableAppUpdate(installedCode)
        } else {
            null
        }
        if (info == null) {
            refreshUpdateBanner()
            return
        }
        if (updateInProgress.get()) {
            return
        }

        if (!packageManager.canRequestPackageInstalls()) {
            pendingUpdateAfterInstallPermission = info
            try {
                val intent = Intent(
                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:$packageName")
                )
                unknownSourcesLauncher.launch(intent)
            } catch (_: ActivityNotFoundException) {
                pendingUpdateAfterInstallPermission = null
                showUpdateError(info, "Unable to open 'Install unknown apps' settings.")
            }
            return
        }

        downloadAndInstallUpdate(info)
    }

    private fun downloadAndInstallUpdate(info: AppUpdateInfo) {
        if (!updateInProgress.compareAndSet(false, true)) return

        mainHandler.post {
            updateBanner.visibility = View.VISIBLE
            updateBannerText.text = "Downloading... 0%"
            updateBannerButton.text = "Downloading..."
            updateBannerButton.isEnabled = false
            updateBannerErrorText.visibility = View.GONE
        }

        updateExecutor.execute {
            val updatesDir = File(cacheDir, "updates")
            val tmpFile = File(updatesDir, "assistant-ui-user.apk.tmp")
            val apkFile = File(updatesDir, "assistant-ui-user.apk")

            try {
                if (!AppUpdatePolicy.isValidApkUrl(info.apkUrl) || !AppUpdatePolicy.isValidSha256(info.sha256)) {
                    throw SecurityException("Invalid update URL or SHA-256 metadata.")
                }

                updatesDir.mkdirs()
                if (tmpFile.exists()) {
                    tmpFile.delete()
                }

                val req = Request.Builder()
                    .url(info.apkUrl)
                    .get()
                    .build()

                updateDownloadClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        throw IllegalStateException("HTTP ${resp.code}")
                    }
                    val finalUrl = resp.request.url.toString()
                    if (!AppUpdatePolicy.isValidApkUrl(finalUrl)) {
                        throw SecurityException("Redirected to untrusted host.")
                    }
                    val body = resp.body ?: throw IllegalStateException("Empty response body.")
                    val totalBytes = body.contentLength()
                    var downloadedBytes = 0L
                    var lastReportedPct = -1
                    var lastProgressPostMs = 0L

                    body.byteStream().use { input ->
                        tmpFile.outputStream().use { output ->
                            val buffer = ByteArray(8192)
                            while (true) {
                                val read = input.read(buffer)
                                if (read <= 0) break
                                output.write(buffer, 0, read)
                                downloadedBytes += read

                                val nowMs = System.currentTimeMillis()
                                if (totalBytes > 0L) {
                                    val pct = ((downloadedBytes * 100L) / totalBytes).toInt().coerceIn(0, 100)
                                    if (pct != lastReportedPct && (pct == 100 || nowMs - lastProgressPostMs >= 200L)) {
                                        lastReportedPct = pct
                                        lastProgressPostMs = nowMs
                                        mainHandler.post {
                                            updateBannerText.text = "Downloading... $pct%"
                                        }
                                    }
                                } else if (nowMs - lastProgressPostMs >= 250L) {
                                    lastProgressPostMs = nowMs
                                    val kb = downloadedBytes / 1024L
                                    mainHandler.post {
                                        updateBannerText.text = "Downloading... ${kb} KB"
                                    }
                                }
                            }
                            output.flush()
                        }
                    }
                }

                val actualSha256 = AppUpdatePolicy.sha256Hex(tmpFile)
                if (!actualSha256.equals(info.sha256, ignoreCase = true)) {
                    tmpFile.delete()
                    throw SecurityException("APK SHA-256 verification failed.")
                }

                if (apkFile.exists()) {
                    apkFile.delete()
                }
                if (!tmpFile.renameTo(apkFile)) {
                    tmpFile.copyTo(apkFile, overwrite = true)
                    tmpFile.delete()
                }

                mainHandler.post {
                    updateInProgress.set(false)
                    refreshUpdateBanner()
                    launchApkInstaller(apkFile)
                }
            } catch (t: Throwable) {
                tmpFile.delete()
                Log.e(TAG, "App update download/verify failed", t)
                mainHandler.post {
                    updateInProgress.set(false)
                    showUpdateError(info, t.message ?: "Download failed.")
                }
            }
        }
    }

    private fun showUpdateError(info: AppUpdateInfo, message: String) {
        updateBanner.visibility = View.VISIBLE
        updateBannerText.text = "Update v${info.versionName} available"
        updateBannerButton.text = "Retry"
        updateBannerButton.isEnabled = true
        updateBannerErrorText.text = "Update failed: $message"
        updateBannerErrorText.visibility = View.VISIBLE
    }

    private fun launchApkInstaller(apkFile: File) {
        try {
            val apkUri = FileProvider.getUriForFile(
                this,
                "${applicationContext.packageName}.fileprovider",
                apkFile
            )
            val installIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(apkUri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(installIntent)
        } catch (t: Throwable) {
            Log.e(TAG, "Unable to launch APK installer", t)
            val installedCode = getInstalledVersionCode()
            val info = if (installedCode > 0L) configStore.getAvailableAppUpdate(installedCode) else null
            if (info != null) {
                showUpdateError(info, "Unable to open package installer.")
            }
        }
    }

    private fun parseErrorDetail(rawBody: String): String? {
        if (rawBody.isBlank()) return null
        return try {
            val json = JSONObject(rawBody)
            json.optString("detail").trim().ifEmpty { null }
        } catch (_: Exception) {
            null
        }
    }

    private fun dp(value: Int): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            resources.displayMetrics
        ).toInt()
    }

    companion object {
        private const val TAG = "MainActivity"
        const val EXTRA_DEEP_LINK_PATH = "extra_deep_link_path"
        const val EXTRA_ACK_ENVELOPE_JSON = "extra_ack_envelope_json"
        const val EXTRA_TRIGGER_APP_UPDATE = "extra_trigger_app_update"

        fun extractSessionCookieValueFromSetCookieHeaders(headers: List<String>): String {
            val prefix = "${ConfigStore.AUTH_COOKIE_NAME}="
            for (header in headers) {
                val firstSegment = header.substringBefore(';').trim()
                if (firstSegment.startsWith(prefix)) {
                    val value = firstSegment.removePrefix(prefix).trim().trim('"')
                    if (value.isNotEmpty()) {
                        return value
                    }
                }
            }
            return ""
        }

        fun extractCookieFromCookieHeader(cookieHeader: String?, cookieName: String): String {
            if (cookieHeader.isNullOrBlank()) return ""
            val prefix = "$cookieName="
            for (part in cookieHeader.split(';')) {
                val trimmed = part.trim()
                if (trimmed.startsWith(prefix)) {
                    return trimmed.removePrefix(prefix).trim().trim('"')
                }
            }
            return ""
        }
    }
}
