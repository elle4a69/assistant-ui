# Keep JavascriptInterface methods exposed to the origin-locked WebView
-keepclassmembers class au.assistantui.employee.UserJsBridge {
    @android.webkit.JavascriptInterface <methods>;
}
