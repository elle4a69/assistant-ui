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
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.util.Log
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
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
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class MainActivity : AppCompatActivity() {

    private lateinit var configStore: ConfigStore
    private lateinit var readinessSheet: ReadinessSheet

    private lateinit var rootFrame: FrameLayout
    private lateinit var setupScrollView: ScrollView
    private lateinit var webContainer: FrameLayout
    private lateinit var webView: WebView
    private lateinit var offlineBanner: LinearLayout
    private lateinit var offlineBannerText: TextView

    private lateinit var serverUrlInput: EditText
    private lateinit var usernameInput: EditText
    private lateinit var passwordInput: EditText
    private lateinit var setupErrorBanner: TextView
    private lateinit var loginButton: Button
    private lateinit var loginProgress: ProgressBar

    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()

    private val authHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(12, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private var pendingWebRtcMicRequest: PermissionRequest? = null
    private var pendingFileChooserCallback: ValueCallback<Array<Uri>>? = null
    private var pendingDeepLinkPath: String? = null

    private val generalPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) {
        readinessSheet.refreshIfShowing()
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
                EmployeeEventForegroundService.ACTION_WEBVIEW_RELOAD -> {
                    if (configStore.hasAuthenticatedSession()) {
                        webView.clearCache(true)
                        val currentUrl = webView.url
                        if (!currentUrl.isNullOrBlank() &&
                            OriginValidator.matchesConfiguredOrigin(currentUrl, configStore.serverOrigin)
                        ) {
                            webView.reload()
                        } else {
                            loadEmployeePath("/bookings")
                        }
                    }
                }
                EmployeeEventForegroundService.ACTION_AUTH_REVOKED -> {
                    val reason = intent.getStringExtra(EmployeeEventForegroundService.EXTRA_REASON)
                        ?: "Session expired. Please sign in again."
                    performLocalLogoutCleanup(reason)
                }
                EmployeeEventForegroundService.ACTION_SSE_BRIDGE_EVENT -> {
                    val eventType = intent.getStringExtra(EmployeeEventForegroundService.EXTRA_EVENT_TYPE)
                        .orEmpty()
                    readinessSheet.refreshIfShowing()
                    if (eventType.isNotEmpty() && webContainer.visibility == View.VISIBLE) {
                        val safeEvent = JSONObject.quote(eventType)
                        webView.evaluateJavascript(
                            "window.dispatchEvent(new CustomEvent('employee-native-sse', { detail: { type: $safeEvent } }));",
                            null
                        )
                    }
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        configStore = ConfigStore(this)
        AlarmEngine.getInstance(this).recoverStaleVolumeIfNeeded()

        readinessSheet = ReadinessSheet(
            activity = this,
            configStore = configStore,
            onRequestPermission = { perm -> generalPermissionLauncher.launch(perm) },
            onSwitchServerOrLogout = { executeLogoutAndShowSetup("Signed out.") }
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
        try {
            CookieManager.getInstance().flush()
        } catch (_: Exception) {
        }

        if (configStore.hasAuthenticatedSession()) {
            startMonitorSafely()
            if (configStore.voiceTriggerEnabled &&
                ContextCompat.checkSelfPermission(
                    this,
                    Manifest.permission.RECORD_AUDIO
                ) == PackageManager.PERMISSION_GRANTED
            ) {
                try {
                    EmployeeEventForegroundService.refreshVoiceTrigger(this)
                } catch (t: Throwable) {
                    Log.w(TAG, "Unable to refresh voice trigger FGS from onResume", t)
                }
            }
            verifySessionAndBuildIdAsync()
        }
    }

    override fun onDestroy() {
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

        if (configStore.hasAuthenticatedSession()) {
            syncConfigStoreCookieIntoWebView(configStore.serverOrigin, configStore.sessionCookieValue)
            showWebWorkspace()
            startMonitorSafely()
            loadEmployeePath(deepLink ?: if (isInitialCreate) "/bookings" else null)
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
            text = "Assistant Employee Shell"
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
            setText(configStore.serverOrigin.ifEmpty { "https://assistant-ui-hub.fly.dev" })
        }
        container.addView(
            serverUrlInput,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        )

        container.addView(buildFieldLabel("Employee Username"))
        usernameInput = buildStyledInput(
            hintText = "employee",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
        ).apply {
            setText(configStore.employeeUsername.ifEmpty { "employee" })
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
            hintText = "Enter employee password",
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

            addJavascriptInterface(
                EmployeeJsBridge(
                    context = this@MainActivity,
                    configStore = configStore,
                    currentWebViewUrlProvider = { this.url },
                    onOpenDeviceReadiness = {
                        mainHandler.post { readinessSheet.show() }
                    },
                    onLogoutRequested = {
                        mainHandler.post { executeLogoutAndShowSetup("Signed out.") }
                    }
                ),
                "EmployeeBridge"
            )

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
                        if (path == "/api/auth/logout") {
                            mainHandler.postDelayed({
                                reconcileWebCookieState(allowLogoutIfMissing = true)
                            }, 650L)
                        } else if (path == "/api/auth/login") {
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

        frame.addView(
            webView,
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
            showSetupError("Employee username and password are required.")
            return
        }

        setupErrorBanner.visibility = View.GONE
        loginButton.isEnabled = false
        loginProgress.visibility = View.VISIBLE

        ioExecutor.execute {
            try {
                val loginPayload = JSONObject()
                    .put("username", username)
                    .put("password", password)
                    .toString()

                val loginReq = Request.Builder()
                    .url("$canonicalOrigin/api/auth/login")
                    .header("Accept", "application/json")
                    .post(loginPayload.toRequestBody("application/json; charset=utf-8".toMediaType()))
                    .build()

                var extractedSessionToken = ""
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

                    val cookies = resp.headers("Set-Cookie")
                    setCookieHeaders.addAll(cookies)
                    extractedSessionToken = extractSessionCookieValueFromSetCookieHeaders(cookies)
                }

                if (extractedSessionToken.isEmpty()) {
                    postLoginError("Server response did not include an ${ConfigStore.AUTH_COOKIE_NAME} session cookie.")
                    return@execute
                }

                // Verify employee / admin access against /api/employee/app-config (fail-closed)
                val appConfigReq = Request.Builder()
                    .url("$canonicalOrigin/api/employee/app-config")
                    .header("Accept", "application/json")
                    .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$extractedSessionToken")
                    .get()
                    .build()

                var initialConfigJson: JSONObject? = null
                authHttpClient.newCall(appConfigReq).execute().use { cfgResp ->
                    val cfgBody = cfgResp.body?.string().orEmpty()
                    if (!cfgResp.isSuccessful) {
                        val detail = parseErrorDetail(cfgBody)
                            ?: "Employee workspace access rejected (HTTP ${cfgResp.code})."
                        postLoginError(detail)
                        return@execute
                    }
                    if (cfgBody.isNotBlank()) {
                        initialConfigJson = JSONObject(cfgBody)
                    }
                }

                configStore.serverOrigin = canonicalOrigin
                configStore.employeeUsername = username
                configStore.sessionCookieValue = extractedSessionToken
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
                    loadEmployeePath(targetPath)

                    val status = EmployeeJsBridge.buildReadinessStatusJson(this, configStore)
                    if (!status.optBoolean("allReady", false) && !configStore.firstReadinessPromptShown) {
                        configStore.firstReadinessPromptShown = true
                        readinessSheet.show()
                    }
                }
            } catch (t: Throwable) {
                Log.e(TAG, "Native employee login failed", t)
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
        } else if (webToken.isEmpty() && allowLogoutIfMissing && configStore.hasAuthenticatedSession()) {
            performLocalLogoutCleanup("Signed out from Employee Workspace.")
        }
    }

    private fun verifySessionAndBuildIdAsync() {
        val origin = configStore.serverOrigin
        val cookie = configStore.sessionCookieValue
        if (origin.isEmpty() || cookie.isEmpty()) return

        ioExecutor.execute {
            val req = Request.Builder()
                .url("$origin/api/employee/app-config")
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
                    if (sync.frontendBuildChanged) {
                        mainHandler.post {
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
            ioExecutor.execute {
                try {
                    val req = Request.Builder()
                        .url("$origin/api/auth/logout")
                        .header("Cookie", "${ConfigStore.AUTH_COOKIE_NAME}=$cookie")
                        .post("{}".toRequestBody("application/json; charset=utf-8".toMediaType()))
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
        EmployeeEventForegroundService.stop(this)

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
        if (configStore.employeeUsername.isNotEmpty()) {
            usernameInput.setText(configStore.employeeUsername)
        }
        if (!reason.isNullOrBlank()) {
            showSetupError(reason)
        } else {
            setupErrorBanner.visibility = View.GONE
        }
    }

    private fun loadEmployeePath(path: String?) {
        val origin = configStore.serverOrigin
        if (origin.isEmpty() || path == null) return
        val safePath = if (path.startsWith("/")) path else "/$path"
        offlineBanner.visibility = View.GONE
        webView.loadUrl("$origin$safePath")
    }

    private fun startMonitorSafely() {
        try {
            EmployeeEventForegroundService.startOrReconnect(this)
        } catch (t: Throwable) {
            Log.e(TAG, "Unable to start EmployeeEventForegroundService", t)
        }
    }

    private fun registerServiceReceivers() {
        val filter = IntentFilter().apply {
            addAction(EmployeeEventForegroundService.ACTION_WEBVIEW_RELOAD)
            addAction(EmployeeEventForegroundService.ACTION_AUTH_REVOKED)
            addAction(EmployeeEventForegroundService.ACTION_SSE_BRIDGE_EVENT)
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
