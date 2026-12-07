# Keep JavascriptInterface methods exposed to the origin-locked WebView
-keepclassmembers class au.assistantui.employee.EmployeeJsBridge {
    @android.webkit.JavascriptInterface <methods>;
}
