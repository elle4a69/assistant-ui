plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val deterministicKeystoreFile = providers.environmentVariable("EMPLOYEE_SHELL_KEYSTORE_PATH")
    .orNull
    ?.let { file(it) }
    ?: rootProject.file("../tmp/android-toolchain/signing/employee-shell.jks")

android {
    namespace = "au.assistantui.employee"
    compileSdk = 34

    defaultConfig {
        applicationId = "au.assistantui.employee"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "1.0.0"
    }

    signingConfigs {
        if (deterministicKeystoreFile.exists()) {
            create("deterministicLocal") {
                storeFile = deterministicKeystoreFile
                storePassword = System.getenv("EMPLOYEE_SHELL_KEYSTORE_PASSWORD")
                    ?: "assistant-employee-local-dev"
                keyAlias = System.getenv("EMPLOYEE_SHELL_KEY_ALIAS")
                    ?: "employee-shell"
                keyPassword = System.getenv("EMPLOYEE_SHELL_KEY_PASSWORD")
                    ?: "assistant-employee-local-dev"
            }
        }
    }

    buildTypes {
        debug {
            if (deterministicKeystoreFile.exists()) {
                signingConfig = signingConfigs.getByName("deterministicLocal")
            }
        }
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            if (deterministicKeystoreFile.exists()) {
                signingConfig = signingConfigs.getByName("deterministicLocal")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    lint {
        abortOnError = true
        checkReleaseBuilds = false
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.activity:activity-ktx:1.9.2")
    implementation("androidx.webkit:webkit:1.11.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
