package au.assistantui.employee

import java.util.Locale

object PhoneNormalizer {

    private val FORMATTING_CHARS_RE = Regex("""[\s().\-]""")
    private val AU_OPTIONAL_TRUNK_ZERO_RE = Regex("""^\+610([23478]\d{8})$""")
    private val AU_DOMESTIC_RE = Regex("""^0([23478]\d{8})$""")
    private val AU_BARE_INTL_RE = Regex("""^61([23478]\d{8})$""")
    private val INTL_DOUBLE_ZERO_RE = Regex("""^00([1-9]\d{6,14})$""")
    private val E164_RE = Regex("""^\+[1-9]\d{6,14}$""")
    private val BARE_DIGITS_RE = Regex("""^[1-9]\d{6,14}$""")

    private val REDACT_PHONE_RE = Regex(
        """(?<!\w)(?:\+?\d[\d\s().\-]{6,17}\d)(?!\w)"""
    )

    /**
     * Normalizes Australian domestic (04xx / 02 / 03 / 07 / 08) and international E.164
     * phone numbers to canonical +61... / +... format, while preserving alphanumeric
     * carrier sender IDs in lowercase.
     */
    fun normalize(raw: String?): String {
        val trimmed = raw?.trim().orEmpty()
        if (trimmed.isEmpty()) return ""

        if (trimmed.any { it.isLetter() }) {
            return trimmed.lowercase(Locale.ROOT)
        }

        val compact = FORMATTING_CHARS_RE.replace(trimmed, "")
        if (compact.isEmpty()) return ""

        AU_OPTIONAL_TRUNK_ZERO_RE.matchEntire(compact)?.let { match ->
            return "+61${match.groupValues[1]}"
        }
        AU_DOMESTIC_RE.matchEntire(compact)?.let { match ->
            return "+61${match.groupValues[1]}"
        }
        AU_BARE_INTL_RE.matchEntire(compact)?.let { match ->
            return "+61${match.groupValues[1]}"
        }
        INTL_DOUBLE_ZERO_RE.matchEntire(compact)?.let { match ->
            return "+${match.groupValues[1]}"
        }
        if (E164_RE.matches(compact)) {
            return compact
        }
        if (BARE_DIGITS_RE.matches(compact)) {
            return "+$compact"
        }
        return compact
    }

    /**
     * Scrubs phone numbers out of free-form text so offline SMS alerts never
     * expose customer phone PII on the Employee device lockscreen.
     */
    fun redactPhoneNumbers(text: String?): String {
        if (text.isNullOrEmpty()) return ""
        return REDACT_PHONE_RE.replace(text) { candidate ->
            val digitsOnly = candidate.value.count { it.isDigit() }
            if (digitsOnly in 8..15) "[redacted-phone]" else candidate.value
        }
    }
}

object SmsTriggerMatcher {

    /**
     * Evaluates whether an incoming SMS matches the server-configured backup trigger
     * sender numbers and optional arrival keywords.
     */
    fun matches(
        sender: String?,
        messageBody: String?,
        configuredSenders: Collection<String>,
        configuredKeywords: Collection<String>
    ): Boolean {
        val normalizedSender = PhoneNormalizer.normalize(sender)
        if (normalizedSender.isEmpty()) return false

        val allowedSenders = configuredSenders
            .map { PhoneNormalizer.normalize(it) }
            .filter { it.isNotEmpty() }
            .toSet()

        if (allowedSenders.isEmpty() || normalizedSender !in allowedSenders) {
            return false
        }

        val activeKeywords = configuredKeywords
            .map { it.trim() }
            .filter { it.isNotEmpty() }

        if (activeKeywords.isEmpty()) {
            return true
        }

        val body = messageBody.orEmpty()
        if (body.isBlank()) {
            return false
        }

        return activeKeywords.any { keyword ->
            body.contains(keyword, ignoreCase = true)
        }
    }
}
