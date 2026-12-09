package au.assistantui.employee

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class AppUpdatePolicyTest {

    private val validSha256 = "a".repeat(64)
    private val validGithubReleaseUrl =
        "https://github.com/elle4a69/assistant-ui/releases/download/v1.0.2/assistant-ui-user.apk"
    private val validObjectsUrl =
        "https://objects.githubusercontent.com/github-production-release-asset-2e65be/12345/app.apk"
    private val validReleaseAssetsUrl =
        "https://release-assets.githubusercontent.com/github-production-release-asset-2e65be/12345/app.apk"

    @Test
    fun `isValidApkUrl accepts allowed HTTPS release and CDN URLs`() {
        assertTrue(AppUpdatePolicy.isValidApkUrl(validGithubReleaseUrl))
        assertTrue(AppUpdatePolicy.isValidApkUrl(validObjectsUrl))
        assertTrue(AppUpdatePolicy.isValidApkUrl(validReleaseAssetsUrl))
        assertTrue(AppUpdatePolicy.isValidApkUrl("  $validGithubReleaseUrl  "))
    }

    @Test
    fun `isValidApkUrl rejects non-HTTPS, wrong repo, untrusted hosts, and traversal`() {
        assertFalse(AppUpdatePolicy.isValidApkUrl(""))
        assertFalse(AppUpdatePolicy.isValidApkUrl("http://github.com/elle4a69/assistant-ui/releases/download/v1.0.2/app.apk"))
        assertFalse(AppUpdatePolicy.isValidApkUrl("https://github.com/other/repo/releases/download/v1.0.2/app.apk"))
        assertFalse(AppUpdatePolicy.isValidApkUrl("https://github.com/elle4a69/assistant-ui/releases/download/"))
        assertFalse(AppUpdatePolicy.isValidApkUrl("https://github.com/elle4a69/assistant-ui/releases/download/../evil.apk"))
        assertFalse(AppUpdatePolicy.isValidApkUrl("https://evil.example.com/app.apk"))
        assertFalse(AppUpdatePolicy.isValidApkUrl("https://user@github.com/elle4a69/assistant-ui/releases/download/v1.0.2/app.apk"))
        assertFalse(AppUpdatePolicy.isValidApkUrl("https://github.com:8443/elle4a69/assistant-ui/releases/download/v1.0.2/app.apk"))
    }

    @Test
    fun `isValidSha256 validates 64-char hex strings`() {
        assertTrue(AppUpdatePolicy.isValidSha256(validSha256))
        assertTrue(AppUpdatePolicy.isValidSha256("0123456789abcdefABCDEF".padEnd(64, '0')))
        assertFalse(AppUpdatePolicy.isValidSha256(""))
        assertFalse(AppUpdatePolicy.isValidSha256("a".repeat(63)))
        assertFalse(AppUpdatePolicy.isValidSha256("a".repeat(65)))
        assertFalse(AppUpdatePolicy.isValidSha256("g".repeat(64)))
    }

    @Test
    fun `isUpdateAvailable enforces versionCode, versionName, URL, and SHA-256`() {
        val valid = AppUpdateInfo(
            versionCode = 2,
            versionName = "1.0.2",
            apkUrl = validGithubReleaseUrl,
            sha256 = validSha256
        )
        assertTrue(AppUpdatePolicy.isUpdateAvailable(1L, valid))
        assertFalse(AppUpdatePolicy.isUpdateAvailable(2L, valid))
        assertFalse(AppUpdatePolicy.isUpdateAvailable(3L, valid))
        assertFalse(AppUpdatePolicy.isUpdateAvailable(1L, null))
        assertFalse(AppUpdatePolicy.isUpdateAvailable(1L, valid.copy(versionName = "  ")))
        assertFalse(AppUpdatePolicy.isUpdateAvailable(1L, valid.copy(apkUrl = "https://evil.com/a.apk")))
        assertFalse(AppUpdatePolicy.isUpdateAvailable(1L, valid.copy(sha256 = "bad-sha")))
    }

    @Test
    fun `sha256Hex computes expected lowercase digest`() {
        val tmp = File.createTempFile("app-update-policy-test", ".bin")
        try {
            tmp.writeBytes("assistant-ui".toByteArray(Charsets.UTF_8))
            val expected = "9eb0f50c11b7ea7ce4d5fbc01702cf3c63d4089b381a19aa845171f3a091b45b"
            assertEquals(expected, AppUpdatePolicy.sha256Hex(tmp))
        } finally {
            tmp.delete()
        }
    }
}
