package au.assistantui.employee

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SmsTriggerMatcherTest {

    @Test
    fun normalizesAustralianDomesticAndInternationalFormats() {
        assertEquals("+61412345678", PhoneNormalizer.normalize("0412 345 678"))
        assertEquals("+61412345678", PhoneNormalizer.normalize("+61 412-345-678"))
        assertEquals("+61412345678", PhoneNormalizer.normalize("61412345678"))
        assertEquals("+61412345678", PhoneNormalizer.normalize("+61 (0) 412 345 678"))
        assertEquals("+61412345678", PhoneNormalizer.normalize("0061412345678"))
        assertEquals("mobilemsg", PhoneNormalizer.normalize("MobileMsg"))
    }

    @Test
    fun matchesEquivalentAustralianSenderFormatsWithoutKeywords() {
        val configuredSenders = setOf("0412 345 678")
        assertTrue(
            SmsTriggerMatcher.matches(
                sender = "+61412345678",
                messageBody = "Any incoming text from gateway",
                configuredSenders = configuredSenders,
                configuredKeywords = emptyList()
            )
        )
        assertFalse(
            SmsTriggerMatcher.matches(
                sender = "+61499999999",
                messageBody = "Any incoming text from gateway",
                configuredSenders = configuredSenders,
                configuredKeywords = emptyList()
            )
        )
    }

    @Test
    fun enforcesCaseInsensitiveKeywordFilterWhenConfigured() {
        val configuredSenders = setOf("+61412345678", "0488111222")
        val keywords = listOf("ARRIVED", "check-in")

        assertTrue(
            SmsTriggerMatcher.matches(
                sender = "0412345678",
                messageBody = "Customer has arrived downstairs",
                configuredSenders = configuredSenders,
                configuredKeywords = keywords
            )
        )
        assertTrue(
            SmsTriggerMatcher.matches(
                sender = "+61 488 111 222",
                messageBody = "New Check-In recorded for 2:00 PM",
                configuredSenders = configuredSenders,
                configuredKeywords = keywords
            )
        )
        assertFalse(
            SmsTriggerMatcher.matches(
                sender = "0412345678",
                messageBody = "General booking confirmation reminder",
                configuredSenders = configuredSenders,
                configuredKeywords = keywords
            )
        )
    }

    @Test
    fun redactsPhoneNumbersFromOfflineSmsAlertPreview() {
        val raw = "Client +61 412 345 678 or 0499-888-777 arrived for 14:30 appointment"
        val scrubbed = PhoneNormalizer.redactPhoneNumbers(raw)
        assertFalse(scrubbed.contains("412"))
        assertFalse(scrubbed.contains("0499"))
        assertTrue(scrubbed.contains("[redacted-phone]"))
        assertTrue(scrubbed.contains("14:30 appointment"))
    }
}
