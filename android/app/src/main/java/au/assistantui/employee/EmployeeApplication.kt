package au.assistantui.employee

import android.app.Application

class EmployeeApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        AppDiagnosticsReporter.install(this)
    }
}
