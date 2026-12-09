import java.io.File
import java.net.URI
import java.util.UUID
import java.util.zip.ZipInputStream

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
        versionCode = System.getenv("ANDROID_VERSION_CODE")?.toIntOrNull() ?: 1
        versionName = System.getenv("ANDROID_VERSION_NAME")?.takeIf { it.isNotBlank() } ?: "1.0.0"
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
    implementation("com.alphacephei:vosk-android:0.3.75")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}

tasks.register("ensureVoskModel") {
    val modelDir = file("src/main/assets/model-en-us")
    val markerFile = file("src/main/assets/model-en-us/am/final.mdl")
    val uuidFile = file("src/main/assets/model-en-us/uuid")
    val toolchainDir = rootProject.file("../tmp/android-toolchain")
    val zipFile = if (toolchainDir.exists()) {
        File(toolchainDir, "vosk-model-small-en-us-0.15.zip")
    } else {
        layout.buildDirectory.file("tmp/vosk-model-small-en-us-0.15.zip").get().asFile
    }

    doLast {
        if (!markerFile.exists()) {
            zipFile.parentFile?.mkdirs()
            if (!zipFile.exists() || zipFile.length() < 10_000_000L) {
                val url = URI("https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip").toURL()
                logger.lifecycle("Downloading Vosk model from $url to ${zipFile.absolutePath}...")
                url.openStream().use { input ->
                    zipFile.outputStream().use { output ->
                        input.copyTo(output)
                    }
                }
            }
            logger.lifecycle("Extracting Vosk model into ${modelDir.absolutePath}...")
            modelDir.mkdirs()
            val prefix = "vosk-model-small-en-us-0.15/"
            ZipInputStream(zipFile.inputStream().buffered()).use { zis ->
                var entry = zis.nextEntry
                while (entry != null) {
                    val relName = if (entry.name.startsWith(prefix)) {
                        entry.name.removePrefix(prefix)
                    } else {
                        entry.name
                    }
                    if (relName.isNotEmpty()) {
                        val outFile = File(modelDir, relName)
                        if (!outFile.canonicalPath.startsWith(modelDir.canonicalPath + File.separator)) {
                            throw GradleException("Zip entry escapes modelDir: ${entry.name}")
                        }
                        if (entry.isDirectory) {
                            outFile.mkdirs()
                        } else {
                            outFile.parentFile?.mkdirs()
                            outFile.outputStream().use { out ->
                                zis.copyTo(out)
                            }
                        }
                    }
                    zis.closeEntry()
                    entry = zis.nextEntry
                }
            }
        }
        if (!uuidFile.exists()) {
            uuidFile.parentFile?.mkdirs()
            uuidFile.writeText(UUID.randomUUID().toString())
        }
    }
}

tasks.named("preBuild").configure {
    dependsOn("ensureVoskModel")
}
