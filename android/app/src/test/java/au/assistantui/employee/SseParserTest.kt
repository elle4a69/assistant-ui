package au.assistantui.employee

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SseParserTest {

    @Test
    fun parsesKeepaliveCommentsAndMultilineDataEventsWithCursorTracking() {
        val parser = SseParser(initialLastEventId = 10L)

        val keepalive = parser.feedLine(": keepalive")
        assertTrue(keepalive is SseDispatch.KeepAliveComment)
        assertEquals(10L, parser.lastEventId)

        assertNull(parser.feedLine("id: 42"))
        assertNull(parser.feedLine("event: arrival_activated"))
        assertNull(
            parser.feedLine(
                """data: {"alertId":"arrival:sess_1","behavior":"continuous_until_ack","""
            )
        )
        assertNull(
            parser.feedLine(
                """data: "title":"Customer Arrived","bodyLines":["Alex • 2:00 PM","+61412345678"],"deepLinkPath":"/arrivals?session=sess_1","ackEndpoint":"/api/arrival/admin/sessions/sess_1/acknowledge"}"""
            )
        )

        val dispatched = parser.feedLine("") as SseDispatch.Message
        assertEquals(42L, dispatched.id)
        assertEquals(42L, parser.lastEventId)
        assertEquals("arrival_activated", dispatched.event)

        val decoded = EmployeeEventDecoder.decode(dispatched.copy(data = dispatched.data.replace("\n", "")))
        assertEquals(1, decoded.size)
        val alert = (decoded.single() as ServerSseAction.Alert).envelope
        assertEquals("arrival:sess_1", alert.alertId)
        assertEquals(AlertBehavior.CONTINUOUS_UNTIL_ACK, alert.behavior)
        assertEquals("/arrivals?session=sess_1", alert.deepLinkPath)
        assertEquals("/api/arrival/admin/sessions/sess_1/acknowledge", alert.ackEndpoint)
        assertEquals("[redacted-phone]", alert.bodyLines[1])
    }

    @Test
    fun decodesCallUpdatedTerminalStateIntoSilenceAndWebViewAction() {
        val msg = SseDispatch.Message(
            id = 77L,
            rawId = "77",
            event = "call_updated",
            data = """{"eventType":"call_updated","sessionId":"s_9","callId":"c_55","status":"ended"}"""
        )

        val actions = EmployeeEventDecoder.decode(msg)
        assertEquals(2, actions.size)
        val silenceAction = actions[0] as ServerSseAction.Alert
        assertEquals(AlertBehavior.SILENCE, silenceAction.envelope.behavior)
        assertEquals("call:c_55", silenceAction.envelope.targetAlertId)

        val callAction = actions[1] as ServerSseAction.CallUpdated
        assertEquals("s_9", callAction.sessionId)
        assertEquals("c_55", callAction.callId)
        assertEquals("ended", callAction.status)
    }

    @Test
    fun decodesUiReloadAndBurstAlerts() {
        val reloadMsg = SseDispatch.Message(
            id = 88L,
            rawId = "88",
            event = "ui_reload",
            data = """{"eventType":"ui_reload","frontendBuildId":"sha256_abc123"}"""
        )
        val reloadActions = EmployeeEventDecoder.decode(reloadMsg)
        val uiReload = reloadActions.single() as ServerSseAction.UiReload
        assertEquals("sha256_abc123", uiReload.frontendBuildId)

        val bookingMsg = SseDispatch.Message(
            id = 89L,
            rawId = "89",
            event = "new_booking",
            data = """{"alertId":"booking:99","title":"New Booking","bodyLines":["Jordan • 60 min"]}"""
        )
        val bookingActions = EmployeeEventDecoder.decode(bookingMsg, defaultNewBookingChimeCount = 3)
        val bookingAlert = (bookingActions.single() as ServerSseAction.Alert).envelope
        assertEquals(AlertBehavior.BURST, bookingAlert.behavior)
        assertEquals(3, bookingAlert.burstCount)
        assertEquals("/bookings", bookingAlert.deepLinkPath)
    }

    @Test
    fun decodesAndRoundTripsAlertModeAndAllowAck() {
        val msg = SseDispatch.Message(
            id = 90L,
            rawId = "90",
            event = "arrival_repeat",
            data = """{"alertId":"followup:1","alertMode":"require_message","title":"You must message the client","deepLinkPath":"/bookings?chat=1"}"""
        )
        val actions = EmployeeEventDecoder.decode(msg)
        val alert = (actions.single() as ServerSseAction.Alert).envelope
        assertEquals("require_message", alert.alertMode)
        assertFalse(alert.allowAck)

        val roundTripped = DeclarativeAlertEnvelope.fromJsonString(alert.toJsonString())
        assertEquals("require_message", roundTripped.alertMode)
        assertFalse(roundTripped.allowAck)

        val explicitAllow = DeclarativeAlertEnvelope.fromJsonString(
            """{"alertId":"followup:2","behavior":"continuous_until_ack","alertMode":"require_message","allowAck":true}"""
        )
        assertEquals("require_message", explicitAllow.alertMode)
        assertTrue(explicitAllow.allowAck)
    }

    @Test
    fun decodesAndRoundTripsMaxDurationMs() {
        val msg = SseDispatch.Message(
            id = 91L,
            rawId = "91",
            event = "booking_end_warning",
            data = """{"alertId":"booking_end:101","category":"booking_end_warning","behavior":"continuous_until_ack","maxDurationMs":30000,"title":"Booking Ending in 5 Minutes","ackEndpoint":"/api/bookings/101/end-warning-ack"}"""
        )
        val actions = EmployeeEventDecoder.decode(msg)
        val alert = (actions.single() as ServerSseAction.Alert).envelope
        assertEquals("booking_end_warning", alert.category)
        assertEquals(30000L, alert.maxDurationMs)

        val roundTripped = DeclarativeAlertEnvelope.fromJsonString(alert.toJsonString())
        assertEquals(30000L, roundTripped.maxDurationMs)

        val withoutDuration = DeclarativeAlertEnvelope.fromJsonString(
            """{"alertId":"booking_end:102","behavior":"continuous_until_ack","maxDurationMs":0}"""
        )
        assertNull(withoutDuration.maxDurationMs)
    }
}
