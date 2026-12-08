package au.assistantui.employee

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Locale

class VoiceTriggerTest {

    private class InMemorySharedPreferences : SharedPreferences {
        private val data = mutableMapOf<String, Any?>()

        override fun getAll(): MutableMap<String, *> = data.toMutableMap()

        override fun getString(key: String?, defValue: String?): String? =
            (data[key] as? String) ?: defValue

        @Suppress("UNCHECKED_CAST")
        override fun getStringSet(key: String?, defValues: MutableSet<String>?): MutableSet<String>? =
            (data[key] as? MutableSet<String>) ?: defValues

        override fun getInt(key: String?, defValue: Int): Int =
            (data[key] as? Int) ?: defValue

        override fun getLong(key: String?, defValue: Long): Long =
            (data[key] as? Long) ?: defValue

        override fun getFloat(key: String?, defValue: Float): Float =
            (data[key] as? Float) ?: defValue

        override fun getBoolean(key: String?, defValue: Boolean): Boolean =
            (data[key] as? Boolean) ?: defValue

        override fun contains(key: String?): Boolean = data.containsKey(key)

        override fun edit(): SharedPreferences.Editor = object : SharedPreferences.Editor {
            private val pending = mutableMapOf<String, Any?>()
            private val removals = mutableSetOf<String>()
            private var clearAll = false

            override fun putString(key: String?, value: String?): SharedPreferences.Editor {
                if (key != null) pending[key] = value
                return this
            }

            override fun putStringSet(key: String?, values: MutableSet<String>?): SharedPreferences.Editor {
                if (key != null) pending[key] = values
                return this
            }

            override fun putInt(key: String?, value: Int): SharedPreferences.Editor {
                if (key != null) pending[key] = value
                return this
            }

            override fun putLong(key: String?, value: Long): SharedPreferences.Editor {
                if (key != null) pending[key] = value
                return this
            }

            override fun putFloat(key: String?, value: Float): SharedPreferences.Editor {
                if (key != null) pending[key] = value
                return this
            }

            override fun putBoolean(key: String?, value: Boolean): SharedPreferences.Editor {
                if (key != null) pending[key] = value
                return this
            }

            override fun remove(key: String?): SharedPreferences.Editor {
                if (key != null) removals.add(key)
                return this
            }

            override fun clear(): SharedPreferences.Editor {
                clearAll = true
                return this
            }

            override fun commit(): Boolean {
                apply()
                return true
            }

            override fun apply() {
                if (clearAll) data.clear()
                removals.forEach { data.remove(it) }
                data.putAll(pending)
            }
        }

        override fun registerOnSharedPreferenceChangeListener(
            listener: SharedPreferences.OnSharedPreferenceChangeListener?
        ) {}

        override fun unregisterOnSharedPreferenceChangeListener(
            listener: SharedPreferences.OnSharedPreferenceChangeListener?
        ) {}
    }

    private fun createInMemoryContext(): Context {
        val prefs = InMemorySharedPreferences()
        return object : ContextWrapper(null) {
            override fun getApplicationContext(): Context = this
            override fun getSharedPreferences(name: String?, mode: Int): SharedPreferences = prefs
        }
    }

    @Test
    fun matchesTriggerPhraseHandlesVoskJsonAndPlainText() {
        assertTrue(
            VoiceTriggerManager.matchesTriggerPhrase(
                """{"partial" : "please help emergency now"}""",
                "emergency"
            )
        )
        assertTrue(
            VoiceTriggerManager.matchesTriggerPhrase(
                """{"text" : "call the police right now"}""",
                "Call the Police!"
            )
        )
        assertTrue(
            VoiceTriggerManager.matchesTriggerPhrase(
                "  RED   CODE!! ",
                "red code"
            )
        )
        assertFalse(
            VoiceTriggerManager.matchesTriggerPhrase(
                """{"partial" : "everything is fine"}""",
                "emergency"
            )
        )
        assertFalse(
            VoiceTriggerManager.matchesTriggerPhrase(
                """{"text" : "nowhere to go"}""",
                "no"
            )
        )
        assertFalse(
            VoiceTriggerManager.matchesTriggerPhrase(
                """{"partial" : ""}""",
                "emergency"
            )
        )
        assertFalse(
            VoiceTriggerManager.matchesTriggerPhrase(
                """{"text" : "emergency"}""",
                "   "
            )
        )
    }

    @Test
    fun configStoreProvidesDefaultsAndSyncsVoiceTriggerFields() {
        val store = ConfigStore(createInMemoryContext())

        // Verify defaults
        assertFalse(store.voiceTriggerEnabled)
        assertEquals(ConfigStore.DEFAULT_VOICE_TRIGGER_PHRASE, store.voiceTriggerPhrase)
        assertEquals(ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_1, store.voiceTriggerMessage1)
        assertEquals(ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_2, store.voiceTriggerMessage2)

        // Sync custom values from /api/employee/app-config JSON
        val payload = JSONObject()
            .put("frontendBuildId", "build-123")
            .put("voiceTriggerEnabled", true)
            .put("voiceTriggerPhrase", "red alert")
            .put("voiceTriggerMessage1", "Police have been notified of this location.")
            .put("voiceTriggerMessage2", "Audio monitoring remains active.")

        store.syncFromAppConfigJson(payload)

        assertTrue(store.voiceTriggerEnabled)
        assertEquals("red alert", store.voiceTriggerPhrase)
        assertEquals("Police have been notified of this location.", store.voiceTriggerMessage1)
        assertEquals("Audio monitoring remains active.", store.voiceTriggerMessage2)

        // Blank values fall back to defaults rather than storing empty strings
        val blankPayload = JSONObject()
            .put("voiceTriggerEnabled", false)
            .put("voiceTriggerPhrase", "   ")
            .put("voiceTriggerMessage1", "")
            .put("voiceTriggerMessage2", " ")

        store.syncFromAppConfigJson(blankPayload)

        assertFalse(store.voiceTriggerEnabled)
        assertEquals(ConfigStore.DEFAULT_VOICE_TRIGGER_PHRASE, store.voiceTriggerPhrase)
        assertEquals(ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_1, store.voiceTriggerMessage1)
        assertEquals(ConfigStore.DEFAULT_VOICE_TRIGGER_MESSAGE_2, store.voiceTriggerMessage2)
        assertEquals(0L, store.voiceGuardUntilMs)
        assertFalse(store.isVoiceGuardActiveNow())
    }

    @Test
    fun configStoreManagesVoiceGuardUntilAndHandlesJsonNullSafely() {
        val store = ConfigStore(createInMemoryContext())

        assertEquals(0L, store.voiceGuardUntilMs)
        assertFalse(store.isVoiceGuardActiveNow(1_000_000L))

        // Valid ISO-8601 timestamp
        val iso = "2026-12-08T10:30:00Z"
        val expectedMs = java.time.Instant.parse(iso).toEpochMilli()
        store.setVoiceGuardUntilIso(iso)
        assertEquals(expectedMs, store.voiceGuardUntilMs)
        assertTrue(store.isVoiceGuardActiveNow(expectedMs - 1L))
        assertFalse(store.isVoiceGuardActiveNow(expectedMs))
        assertFalse(store.isVoiceGuardActiveNow(expectedMs + 1L))

        // Null, blank, "null", and invalid strings reset to 0L
        store.setVoiceGuardUntilIso("null")
        assertEquals(0L, store.voiceGuardUntilMs)

        store.setVoiceGuardUntilIso(iso)
        assertEquals(expectedMs, store.voiceGuardUntilMs)
        store.setVoiceGuardUntilIso("   ")
        assertEquals(0L, store.voiceGuardUntilMs)

        store.setVoiceGuardUntilIso(iso)
        store.setVoiceGuardUntilIso(null)
        assertEquals(0L, store.voiceGuardUntilMs)

        store.setVoiceGuardUntilIso("not-a-timestamp")
        assertEquals(0L, store.voiceGuardUntilMs)

        // syncFromAppConfigJson sets valid voiceGuardUntil
        val activeJson = JSONObject().put("voiceGuardUntil", iso)
        store.syncFromAppConfigJson(activeJson)
        assertEquals(expectedMs, store.voiceGuardUntilMs)

        // syncFromAppConfigJson with JSONObject.NULL clears rather than parsing "null"
        val nullJson = JSONObject().put("voiceGuardUntil", JSONObject.NULL)
        store.syncFromAppConfigJson(nullJson)
        assertEquals(0L, store.voiceGuardUntilMs)

        // syncFromAppConfigJson omitting voiceGuardUntil clears previous guard
        store.syncFromAppConfigJson(activeJson)
        assertEquals(expectedMs, store.voiceGuardUntilMs)
        store.syncFromAppConfigJson(JSONObject())
        assertEquals(0L, store.voiceGuardUntilMs)

        // clearSession resets voiceGuardUntilMs
        store.syncFromAppConfigJson(activeJson)
        assertEquals(expectedMs, store.voiceGuardUntilMs)
        store.clearSession()
        assertEquals(0L, store.voiceGuardUntilMs)
    }

    @Test
    fun selectStrongMaleVoiceNamePrefersEnAuMaleOverFemale() {
        val enAu = Locale("en", "AU")
        val candidates = listOf(
            VoiceCandidate("en-au-x-aua-local", enAu, isNetworkConnectionRequired = false, features = emptySet()),
            VoiceCandidate("en-au-x-aub-local", enAu, isNetworkConnectionRequired = false, features = emptySet()),
            VoiceCandidate("en-au-x-auc-network", enAu, isNetworkConnectionRequired = true, features = emptySet())
        )
        assertEquals("en-au-x-aub-local", selectStrongMaleVoiceName(candidates, enAu))
    }

    @Test
    fun selectStrongMaleVoiceNameFallsBackToEnUsMaleWhenNoEnAuMaleExists() {
        val enAu = Locale("en", "AU")
        val enUs = Locale("en", "US")
        val candidates = listOf(
            VoiceCandidate("en-au-x-aua-local", enAu, isNetworkConnectionRequired = false, features = emptySet()),
            VoiceCandidate("en-us-x-tpf-local", enUs, isNetworkConnectionRequired = false, features = emptySet()),
            VoiceCandidate("en-us-x-tpd-local", enUs, isNetworkConnectionRequired = false, features = emptySet())
        )
        assertEquals("en-us-x-tpd-local", selectStrongMaleVoiceName(candidates, enAu))
    }

    @Test
    fun selectStrongMaleVoiceNamePrefersOfflineOverNetworkWhenMaleScoreMatches() {
        val enAu = Locale("en", "AU")
        val candidates = listOf(
            VoiceCandidate("en-au-x-aud-network", enAu, isNetworkConnectionRequired = true, features = emptySet()),
            VoiceCandidate("en-au-x-aub-local", enAu, isNetworkConnectionRequired = false, features = emptySet())
        )
        assertEquals("en-au-x-aub-local", selectStrongMaleVoiceName(candidates, enAu))
    }

    @Test
    fun selectStrongMaleVoiceNameHandlesEmptyNullNonEnglishAndFemaleOnly() {
        val enAu = Locale("en", "AU")
        assertNull(selectStrongMaleVoiceName(null, enAu))
        assertNull(selectStrongMaleVoiceName(emptyList(), enAu))

        val nonEnglish = listOf(
            VoiceCandidate("fr-fr-x-frb-local", Locale("fr", "FR"), isNetworkConnectionRequired = false, features = setOf("gender=male"))
        )
        assertNull(selectStrongMaleVoiceName(nonEnglish, enAu))

        val femaleOnly = listOf(
            VoiceCandidate("en-au-x-aua-local", enAu, isNetworkConnectionRequired = false, features = emptySet()),
            VoiceCandidate("en-us-x-sfg-local", Locale("en", "US"), isNetworkConnectionRequired = false, features = setOf("gender=female"))
        )
        assertNull(selectStrongMaleVoiceName(femaleOnly, enAu))
    }
}
