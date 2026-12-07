package au.assistantui.employee

import java.net.URI
import java.util.Locale

data class NormalizedOrigin(
    val scheme: String,
    val host: String,
    val effectivePort: Int,
    val canonicalUrl: String
)

sealed class OriginValidationResult {
    data class Valid(val origin: NormalizedOrigin) : OriginValidationResult()
    data class Invalid(val reason: String) : OriginValidationResult()
}

object OriginValidator {

    private val LOOPBACK_HOSTS = setOf(
        "localhost",
        "127.0.0.1",
        "10.0.2.2",
        "::1",
        "[::1]"
    )

    fun isLoopbackHost(host: String): Boolean {
        return host.lowercase(Locale.ROOT) in LOOPBACK_HOSTS
    }

    /**
     * Validates and canonicalizes the Employee server base URL configured during setup.
     * Enforces HTTPS for all remote hosts; permits HTTP only for local loopback/emulator hosts.
     */
    fun validateServerOrigin(rawUrl: String?): OriginValidationResult {
        val trimmed = rawUrl?.trim().orEmpty()
        if (trimmed.isEmpty()) {
            return OriginValidationResult.Invalid("Server URL is required.")
        }

        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return OriginValidationResult.Invalid("Server URL is not a valid URI.")
        }

        val scheme = uri.scheme?.lowercase(Locale.ROOT).orEmpty()
        if (scheme != "https" && scheme != "http") {
            return OriginValidationResult.Invalid("Server URL must use https:// (or http:// for localhost).")
        }

        if (!uri.rawUserInfo.isNullOrEmpty()) {
            return OriginValidationResult.Invalid("Server URL must not embed credentials.")
        }

        val host = uri.host?.lowercase(Locale.ROOT).orEmpty()
        if (host.isEmpty()) {
            return OriginValidationResult.Invalid("Server URL must include a valid host.")
        }

        if (scheme == "http" && !isLoopbackHost(host)) {
            return OriginValidationResult.Invalid("HTTPS is required for all non-local server origins.")
        }

        if (uri.port < -1 || uri.port == 0 || uri.port > 65535) {
            return OriginValidationResult.Invalid("Server URL port is out of range.")
        }

        val rawPath = uri.rawPath.orEmpty()
        if (rawPath.isNotEmpty() && rawPath != "/") {
            return OriginValidationResult.Invalid("Server URL must be a root origin without a subpath (for example https://example.com).")
        }

        if (!uri.rawQuery.isNullOrEmpty() || !uri.rawFragment.isNullOrEmpty()) {
            return OriginValidationResult.Invalid("Server URL must not contain query parameters or fragments.")
        }

        val defaultPort = if (scheme == "https") 443 else 80
        val effectivePort = if (uri.port != -1) uri.port else defaultPort
        val portSuffix = if (effectivePort == defaultPort) "" else ":$effectivePort"
        val canonical = "$scheme://$host$portSuffix"

        return OriginValidationResult.Valid(
            NormalizedOrigin(
                scheme = scheme,
                host = host,
                effectivePort = effectivePort,
                canonicalUrl = canonical
            )
        )
    }

    /**
     * Extracts a normalized origin from any runtime page or WebRTC permission request URI.
     */
    fun parseCandidateOrigin(rawUri: String?): NormalizedOrigin? {
        val trimmed = rawUri?.trim().orEmpty()
        if (trimmed.isEmpty()) return null

        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return null
        }

        val scheme = uri.scheme?.lowercase(Locale.ROOT) ?: return null
        if (scheme != "https" && scheme != "http") return null
        if (!uri.rawUserInfo.isNullOrEmpty()) return null

        val host = uri.host?.lowercase(Locale.ROOT)?.takeIf { it.isNotEmpty() } ?: return null
        if (scheme == "http" && !isLoopbackHost(host)) return null
        if (uri.port < -1 || uri.port == 0 || uri.port > 65535) return null

        val defaultPort = if (scheme == "https") 443 else 80
        val effectivePort = if (uri.port != -1) uri.port else defaultPort
        val portSuffix = if (effectivePort == defaultPort) "" else ":$effectivePort"

        return NormalizedOrigin(
            scheme = scheme,
            host = host,
            effectivePort = effectivePort,
            canonicalUrl = "$scheme://$host$portSuffix"
        )
    }

    /**
     * Strict (scheme.lowercase(), host.lowercase(), effectivePort) comparison
     * guarding WebChromeClient microphone grants andEmployeeBridge actions.
     */
    fun matchesConfiguredOrigin(candidateUri: String?, configuredServerUrl: String?): Boolean {
        val configuredResult = validateServerOrigin(configuredServerUrl)
        if (configuredResult !is OriginValidationResult.Valid) {
            return false
        }
        val candidate = parseCandidateOrigin(candidateUri) ?: return false
        val configured = configuredResult.origin
        return candidate.scheme == configured.scheme &&
            candidate.host == configured.host &&
            candidate.effectivePort == configured.effectivePort
    }
}
