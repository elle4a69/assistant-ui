package au.assistantui.employee

import java.io.File
import java.net.URI
import java.security.MessageDigest

data class AppUpdateInfo(
    val versionCode: Int,
    val versionName: String,
    val apkUrl: String,
    val sha256: String
)

object AppUpdatePolicy {

    private const val GITHUB_HOST = "github.com"
    private const val GITHUB_RELEASE_PATH_PREFIX = "/elle4a69/assistant-ui/releases/download/"
    private val ALLOWED_CDN_HOSTS = setOf(
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com"
    )
    private val SHA256_REGEX = Regex("^[0-9a-fA-F]{64}$")

    fun isValidApkUrl(url: String): Boolean {
        val trimmed = url.trim()
        if (trimmed.isEmpty()) return false
        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return false
        }
        val scheme = uri.scheme?.lowercase() ?: return false
        if (scheme != "https") return false
        if (uri.userInfo != null) return false
        if (uri.port != -1 && uri.port != 443) return false

        val host = uri.host?.lowercase() ?: return false
        val path = uri.path.orEmpty()
        if (path.isEmpty() || path.contains("..")) return false

        return when {
            host == GITHUB_HOST ->
                path.startsWith(GITHUB_RELEASE_PATH_PREFIX) &&
                    path.length > GITHUB_RELEASE_PATH_PREFIX.length
            host in ALLOWED_CDN_HOSTS -> path.length > 1
            else -> false
        }
    }

    fun isValidSha256(sha256: String): Boolean {
        return SHA256_REGEX.matches(sha256.trim())
    }

    fun isUpdateAvailable(installedVersionCode: Long, candidate: AppUpdateInfo?): Boolean {
        if (candidate == null) return false
        if (candidate.versionCode.toLong() <= installedVersionCode) return false
        if (candidate.versionName.isBlank()) return false
        if (!isValidApkUrl(candidate.apkUrl)) return false
        if (!isValidSha256(candidate.sha256)) return false
        return true
    }

    fun sha256Hex(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(8192)
        file.inputStream().use { input ->
            while (true) {
                val read = input.read(buffer)
                if (read <= 0) break
                digest.update(buffer, 0, read)
            }
        }
        return digest.digest().joinToString(separator = "") { byte ->
            "%02x".format(byte)
        }
    }
}
