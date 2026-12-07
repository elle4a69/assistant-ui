package au.assistantui.employee

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OriginValidatorTest {

    @Test
    fun enforcesHttpsForRemoteHostsAndAllowsLoopbackHttp() {
        val validRemote = OriginValidator.validateServerOrigin("https://Portal.Example.com:443/")
        assertTrue(validRemote is OriginValidationResult.Valid)
        val origin = (validRemote as OriginValidationResult.Valid).origin
        assertEquals("https", origin.scheme)
        assertEquals("portal.example.com", origin.host)
        assertEquals(443, origin.effectivePort)
        assertEquals("https://portal.example.com", origin.canonicalUrl)

        val invalidCleartextRemote = OriginValidator.validateServerOrigin("http://portal.example.com")
        assertTrue(invalidCleartextRemote is OriginValidationResult.Invalid)

        val validEmulatorLoopback = OriginValidator.validateServerOrigin("http://10.0.2.2:8000")
        assertTrue(validEmulatorLoopback is OriginValidationResult.Valid)
        assertEquals(
            "http://10.0.2.2:8000",
            (validEmulatorLoopback as OriginValidationResult.Valid).origin.canonicalUrl
        )

        val validLocalhost = OriginValidator.validateServerOrigin("http://localhost:5173/")
        assertTrue(validLocalhost is OriginValidationResult.Valid)
    }

    @Test
    fun rejectsSubpathsCredentialsAndMalformedUrls() {
        assertTrue(
            OriginValidator.validateServerOrigin("https://user:secret@example.com")
                is OriginValidationResult.Invalid
        )
        assertTrue(
            OriginValidator.validateServerOrigin("https://example.com/subpath")
                is OriginValidationResult.Invalid
        )
        assertTrue(
            OriginValidator.validateServerOrigin("javascript:alert(1)")
                is OriginValidationResult.Invalid
        )
    }

    @Test
    fun matchesStrictSchemeHostAndEffectivePortOnPermissionChecks() {
        val configured = "https://assistant.example.au"

        assertTrue(
            OriginValidator.matchesConfiguredOrigin(
                "https://ASSISTANT.example.au:443/arrivals?session=abc",
                configured
            )
        )
        assertFalse(
            OriginValidator.matchesConfiguredOrigin(
                "https://assistant.example.au:8443/arrivals",
                configured
            )
        )
        assertFalse(
            OriginValidator.matchesConfiguredOrigin(
                "http://assistant.example.au/arrivals",
                configured
            )
        )
        assertFalse(
            OriginValidator.matchesConfiguredOrigin(
                "https://assistant.example.au.attacker.net/arrivals",
                configured
            )
        )
    }

    @Test
    fun extractsSessionCookieValuesDeterministically() {
        val setCookies = listOf(
            "other_cookie=123; Path=/",
            "assistant_ui_admin_session=signed_emp_token_xyz; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax; Secure"
        )
        assertEquals(
            "signed_emp_token_xyz",
            MainActivity.extractSessionCookieValueFromSetCookieHeaders(setCookies)
        )
        assertEquals(
            "signed_emp_token_xyz",
            MainActivity.extractCookieFromCookieHeader(
                "theme=dark; assistant_ui_admin_session=signed_emp_token_xyz",
                ConfigStore.AUTH_COOKIE_NAME
            )
        )
    }
}
