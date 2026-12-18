"""Stable, assistant-facing booking discovery tools.

The language model talks to this small contract instead of knowing whether
availability comes from the legacy calendar or the FastAPI Bookings service.
Booking creation remains behind the separate propose/confirm authorization
boundary in ``main.py``.
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Protocol
from urllib import error, parse, request
from zoneinfo import ZoneInfo



class BookingToolError(RuntimeError):
    """A safe, expected failure while querying a booking provider."""


class BookingDiscoveryProvider(Protocol):
    def list_services(self) -> list[dict[str, Any]]: ...

    def search_availability(
        self,
        service_id: str,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> list[dict[str, Any]]: ...


class BookingToolSuite:
    """Consistent read-only tools suitable for direct LLM function calling."""

    def __init__(
        self,
        provider: BookingDiscoveryProvider,
        timezone_name: str | None = None,
        now_factory: Callable[[], datetime] | None = None,
        account_key: str | None = None,
        min_notice_minutes_loader: Callable[[], int] | None = None,
        max_days_ahead_loader: Callable[[], int] | None = None,
    ) -> None:
        self.provider = provider
        if account_key is not None:
            if "config.timezone" in sys.modules:
                from config.timezone import get_tenant_timezone
            else:
                try:
                    from backend.config.timezone import get_tenant_timezone
                except ImportError:
                    from config.timezone import get_tenant_timezone
            tz = get_tenant_timezone(account_key, required_for_scheduling=True)
            self.timezone = tz
            self.timezone_name = tz.key if hasattr(tz, "key") else str(tz)
        else:
            if timezone_name is None:
                timezone_name = "Australia/Melbourne"
            self.timezone_name = timezone_name
            self.timezone = ZoneInfo(timezone_name)

        self.now_factory = now_factory or (lambda: datetime.now(self.timezone))
        self.min_notice_minutes_loader = min_notice_minutes_loader
        self.max_days_ahead_loader = max_days_ahead_loader

    def current_time(self) -> dict[str, Any]:
        now = self._now()
        return {
            "status": "ok",
            "timezone": self.timezone_name,
            "current_time": now.isoformat(),
            "local_date": now.date().isoformat(),
            "weekday": now.strftime("%A"),
        }

    def services(self) -> dict[str, Any]:
        services = self.provider.list_services()
        return {"status": "ok", "services": services, "count": len(services)}

    def times_today(self, service_id: str, limit: int = 8) -> dict[str, Any]:
        return self._times_for_date(service_id, self._now().date(), limit)

    def times_tomorrow(self, service_id: str, limit: int = 8) -> dict[str, Any]:
        return self._times_for_date(
            service_id,
            self._now().date() + timedelta(days=1),
            limit,
        )

    def next_available(
        self,
        service_id: str,
        after: str | None = None,
        horizon_days: int = 60,
    ) -> dict[str, Any]:
        start = self._parse_after(after)
        max_days = self._max_days_ahead()
        effective_horizon = max(1, min(horizon_days, max_days if max_days is not None else 180))
        if max_days is not None:
            horizon_end = self._now() + timedelta(days=max_days)
            end = min(start + timedelta(days=effective_horizon), horizon_end)
            if start >= end:
                return {
                    "status": "ok",
                    "timezone": self.timezone_name,
                    "service_id": service_id,
                    "next_available": None,
                }
        else:
            end = start + timedelta(days=effective_horizon)
        slots = self.provider.search_availability(service_id, start, end, 1)
        return {
            "status": "ok",
            "timezone": self.timezone_name,
            "service_id": service_id,
            "next_available": slots[0] if slots else None,
        }

    def check_exact_time(self, service_id: str, start_time: str) -> dict[str, Any]:
        """Authoritatively evaluate one customer-requested local start time.

        The exact candidate is queried first. Broader day searches are used
        only to find alternatives after that exact result is known.
        """
        start = self._parse_requested_start(start_time)
        earliest = self._earliest()
        max_days = self._max_days_ahead()
        outside_horizon = max_days is not None and start > self._now() + timedelta(days=max_days)
        if start < earliest or outside_horizon:
            exact_slot = None
        else:
            checker = getattr(self.provider, "check_exact_time", None)
            if callable(checker):
                exact_slot = checker(service_id, start)
            else:
                exact_slot = next((
                    item for item in self.provider.search_availability(
                        service_id, start, start + timedelta(minutes=1), 8,
                    )
                    if self._same_start(item.get("start_time"), start)
                ), None)
        before, after = self._nearest_alternatives(service_id, start)
        return {
            "status": "ok",
            "timezone": self.timezone_name,
            "service_id": service_id,
            "requested_slot": start.isoformat(),
            "available": exact_slot is not None,
            "exact_slot": exact_slot,
            "nearest_before": before,
            "nearest_after": after,
        }

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch one model tool call and return a customer-safe JSON object."""
        try:
            if tool_name == "get_current_time":
                return self.current_time()
            if tool_name == "list_booking_services":
                return self.services()
            if tool_name == "get_times_today":
                return self.times_today(str(arguments.get("service_id", "")))
            if tool_name == "get_times_tomorrow":
                return self.times_tomorrow(str(arguments.get("service_id", "")))
            if tool_name == "get_next_available":
                return self.next_available(
                    str(arguments.get("service_id", "")),
                    arguments.get("after"),
                )
            if tool_name == "check_exact_time":
                return self.check_exact_time(
                    str(arguments.get("service_id", "")),
                    str(arguments.get("start_time", "")),
                )
        except (BookingToolError, OSError, ValueError) as exc:
            return {"status": "unavailable", "reason": str(exc)}
        return {"status": "rejected", "reason": f"Unknown booking tool: {tool_name}"}

    def _now(self) -> datetime:
        value = self.now_factory()
        if value.tzinfo is None:
            return value.replace(tzinfo=self.timezone)
        return value.astimezone(self.timezone)

    def _min_notice_minutes(self) -> int:
        if self.min_notice_minutes_loader is None:
            return 0
        try:
            return max(0, int(self.min_notice_minutes_loader() or 0))
        except (TypeError, ValueError):
            return 0

    def _max_days_ahead(self) -> int | None:
        if self.max_days_ahead_loader is None:
            return None
        value = self.max_days_ahead_loader()
        if isinstance(value, bool) or isinstance(value, float):
            raise BookingToolError(f"Invalid maxDaysAhead configuration: {value!r}")
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise BookingToolError(f"Invalid maxDaysAhead configuration: {value!r}") from exc
        if parsed < 1 or parsed > 365:
            raise BookingToolError(f"maxDaysAhead out of range (1..365): {parsed}")
        return parsed

    def _earliest(self) -> datetime:
        return self._now() + timedelta(minutes=self._min_notice_minutes())

    def _parse_after(self, value: str | None) -> datetime:
        earliest = self._earliest()
        if not value:
            return earliest
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self.timezone)
        return max(parsed.astimezone(self.timezone), earliest)

    def _parse_requested_start(self, value: str) -> datetime:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=self.timezone)
        return parsed.astimezone(self.timezone)

    def _same_start(self, value: Any, requested: datetime) -> bool:
        try:
            return self._parse_requested_start(str(value)).replace(second=0, microsecond=0) == requested.replace(second=0, microsecond=0)
        except (TypeError, ValueError):
            return False

    def _nearest_alternatives(self, service_id: str, requested: datetime) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        before = None
        after = None
        earliest = self._earliest()
        for offset in range(31):
            if before is None:
                day_start = datetime.combine(requested.date() - timedelta(days=offset), time.min, self.timezone)
                day_end = day_start + timedelta(days=1)
                if day_end > earliest:
                    search_start = max(day_start, earliest)
                    candidates = [
                        item for item in self.provider.search_availability(service_id, search_start, day_end, 128)
                        if (slot_start := self._slot_start(item)) and earliest <= slot_start < requested
                    ]
                    if candidates:
                        before = max(candidates, key=self._slot_start)
            if after is None:
                day_start = datetime.combine(requested.date() + timedelta(days=offset), time.min, self.timezone)
                day_end = day_start + timedelta(days=1)
                if day_end > earliest:
                    search_start = max(day_start, earliest)
                    candidates = [
                        item for item in self.provider.search_availability(service_id, search_start, day_end, 128)
                        if (slot_start := self._slot_start(item)) and slot_start >= earliest and slot_start > requested
                    ]
                    if candidates:
                        after = min(candidates, key=self._slot_start)
            if before is not None and after is not None:
                break
        return before, after

    def _slot_start(self, item: dict[str, Any]) -> datetime | None:
        try:
            return self._parse_requested_start(str(item.get("start_time")))
        except (TypeError, ValueError):
            return None

    def _format_range_clock(self, dt: datetime, local_date: date) -> str:
        if (
            dt.date() > local_date
            and dt.hour == 0
            and dt.minute == 0
            and dt.second == 0
            and dt.microsecond == 0
        ):
            return "24:00"
        return dt.strftime("%H:%M")

    def _contiguous_ranges(
        self,
        slots: list[dict[str, Any]],
        local_date: date,
    ) -> list[dict[str, str]]:
        intervals: list[tuple[datetime, datetime]] = []
        for item in slots:
            start_dt = self._slot_start(item)
            try:
                end_dt = self._parse_requested_start(str(item.get("end_time")))
            except (TypeError, ValueError):
                end_dt = None
            if start_dt is None or end_dt is None or end_dt <= start_dt:
                continue
            intervals.append((start_dt, end_dt))
        if not intervals:
            return []
        intervals.sort(key=lambda pair: (pair[0], pair[1]))
        merged: list[list[datetime]] = [[intervals[0][0], intervals[0][1]]]
        for start_dt, end_dt in intervals[1:]:
            if start_dt <= merged[-1][1]:
                if end_dt > merged[-1][1]:
                    merged[-1][1] = end_dt
            else:
                merged.append([start_dt, end_dt])
        return [
            {
                "start": self._format_range_clock(start_dt, local_date),
                "end": self._format_range_clock(end_dt, local_date),
            }
            for start_dt, end_dt in merged
        ]

    def _sample_slots(
        self,
        all_slots: list[dict[str, Any]],
        limit: int,
    ) -> list[dict[str, Any]]:
        effective_limit = max(1, min(limit, 24))
        if len(all_slots) <= effective_limit:
            return list(all_slots)
        daytime = [
            slot for slot in all_slots
            if (dt := self._slot_start(slot)) is not None and 6 <= dt.hour < 23
        ]
        pool = daytime if len(daytime) >= effective_limit else all_slots
        if len(pool) <= effective_limit:
            return list(pool)
        if effective_limit == 1:
            return [pool[0]]
        picked: list[dict[str, Any]] = []
        seen: set[int] = set()
        last_idx = len(pool) - 1
        for i in range(effective_limit):
            idx = round(i * last_idx / (effective_limit - 1))
            if idx not in seen:
                seen.add(idx)
                picked.append(pool[idx])
        return picked

    def _times_for_date(
        self,
        service_id: str,
        local_date: date,
        limit: int,
    ) -> dict[str, Any]:
        now = self._now()
        max_days = self._max_days_ahead()
        if max_days is not None and local_date > now.date() + timedelta(days=max_days):
            return {
                "status": "ok",
                "timezone": self.timezone_name,
                "service_id": service_id,
                "date": local_date.isoformat(),
                "weekday": local_date.strftime("%A"),
                "available": False,
                "reason": f"Outside booking window (up to {max_days} days ahead).",
                "slots": [],
                "count": 0,
                "total_count": 0,
                "contiguous_ranges": [],
                "window_start": None,
                "window_end": None,
                "truncated": False,
                "small_hours": bool(now.hour < 6),
            }
        day_start = datetime.combine(local_date, time.min, self.timezone)
        day_end = day_start + timedelta(days=1)
        search_start = max(day_start, self._earliest())
        all_slots = self.provider.search_availability(
            service_id,
            search_start,
            day_end,
            96,
        )
        contiguous_ranges = self._contiguous_ranges(all_slots, local_date)
        sampled_slots = self._sample_slots(all_slots, limit)
        return {
            "status": "ok",
            "timezone": self.timezone_name,
            "service_id": service_id,
            "date": local_date.isoformat(),
            "weekday": local_date.strftime("%A"),
            "available": bool(all_slots),
            "slots": sampled_slots,
            "count": len(sampled_slots),
            "total_count": len(all_slots),
            "contiguous_ranges": contiguous_ranges,
            "window_start": contiguous_ranges[0]["start"] if contiguous_ranges else None,
            "window_end": contiguous_ranges[-1]["end"] if contiguous_ranges else None,
            "truncated": len(all_slots) > len(sampled_slots),
            "small_hours": bool(now.hour < 6),
        }


class LegacyCalendarDiscoveryProvider:
    """Adapter for the application's current Settings + calendar data."""

    def __init__(
        self,
        services_loader: Callable[[], list[dict[str, Any]]],
        working_hours_loader: Callable[[], list[dict[str, Any]]],
        busy_slots_loader: Callable[[datetime, datetime], list[dict[str, datetime]]],
        timezone_name: str,
        slot_interval_minutes: int = 15,
    ) -> None:
        self.services_loader = services_loader
        self.working_hours_loader = working_hours_loader
        self.busy_slots_loader = busy_slots_loader
        self.timezone = ZoneInfo(timezone_name)
        self.slot_interval_minutes = slot_interval_minutes

    def list_services(self) -> list[dict[str, Any]]:
        services = []
        for service in self.services_loader():
            if (
                not isinstance(service, dict)
                or service.get("isActive", True) is False
                or not service.get("id")
                or not service.get("name")
            ):
                continue
            public_service = {
                "id": str(service.get("id", "")),
                "name": str(service.get("name", "")),
                "description": service.get("description"),
                "price": service.get("price"),
            }
            if service.get("showDuration", True) is not False:
                public_service["duration_minutes"] = int(service.get("duration", 60))
            services.append(public_service)
        return services

    def search_availability(
        self,
        service_id: str,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        service = next(
            (
                item for item in self.services_loader()
                if (
                    isinstance(item, dict)
                    and item.get("isActive", True) is not False
                    and str(item.get("id", "")) == service_id
                )
            ),
            None,
        )
        if not service:
            raise BookingToolError("That service is not available.")
        duration = timedelta(minutes=max(1, int(service.get("duration", 60))))
        buffer_delta = timedelta(minutes=max(0, int(service.get("bufferMinutes") or 0)))
        hours = {
            item.get("day"): item
            for item in self.working_hours_loader()
            if isinstance(item, dict) and item.get("day")
        }
        busy = self.busy_slots_loader(start, end + buffer_delta)
        cursor = self._round_up(start)
        slots: list[dict[str, Any]] = []
        while cursor < end and len(slots) < limit:
            day = hours.get(cursor.strftime("%A"))
            if day and day.get("enabled"):
                slots_list = day.get("slots")
                if slots_list is not None:
                    allowed_slots = set(slots_list)
                    candidate = self._round_up(cursor)
                    candidate_end = candidate + duration
                    ends_at_next_midnight = (
                        candidate_end.date() == candidate.date() + timedelta(days=1)
                        and candidate_end.hour == 0
                        and candidate_end.minute == 0
                        and candidate_end.second == 0
                        and candidate_end.microsecond == 0
                    )
                    if (
                        (candidate.date() == candidate_end.date() or ends_at_next_midnight)
                        and candidate_end <= end
                        and allowed_slots
                    ):
                        c_start_m = candidate.hour * 60 + candidate.minute
                        c_end_m = 24 * 60 if ends_at_next_midnight else candidate_end.hour * 60 + candidate_end.minute
                        k_min = c_start_m // 30
                        k_max = (c_end_m - 1) // 30
                        if all(
                            f"{(k * 30) // 60:02d}:{(k * 30) % 60:02d}" in allowed_slots
                            for k in range(k_min, k_max + 1)
                        ):
                            if not any(
                                candidate < item["end"] and (candidate_end + buffer_delta) > item["start"]
                                for item in busy
                            ):
                                slots.append({
                                    "service_id": str(service["id"]),
                                    "service_name": str(service["name"]),
                                    "start_time": candidate.isoformat(),
                                    "end_time": candidate_end.isoformat(),
                                })
                else:
                    opening = self._at_local_time(cursor, str(day.get("open", "09:00")))
                    closing = self._at_local_time(cursor, str(day.get("close", "17:00")))
                    candidate = max(cursor, opening)
                    candidate = self._round_up(candidate)
                    candidate_end = candidate + duration
                    if candidate_end <= closing and candidate_end <= end:
                        if not any(
                            candidate < item["end"] and (candidate_end + buffer_delta) > item["start"]
                            for item in busy
                        ):
                            slots.append({
                                "service_id": str(service["id"]),
                                "service_name": str(service["name"]),
                                "start_time": candidate.isoformat(),
                                "end_time": candidate_end.isoformat(),
                            })
            cursor += timedelta(minutes=self.slot_interval_minutes)
        return slots

    def check_exact_time(self, service_id: str, start: datetime) -> dict[str, Any] | None:
        service = next((
            item for item in self.services_loader()
            if (
                isinstance(item, dict)
                and item.get("isActive", True) is not False
                and str(item.get("id", "")) == service_id
            )
        ), None)
        if not service:
            raise BookingToolError("That service is not available.")
        duration = timedelta(minutes=max(1, int(service.get("duration", 60))))
        slots = self.search_availability(service_id, start, start + duration, 1)
        return next((item for item in slots if item["start_time"] == start.astimezone(self.timezone).isoformat()), None)

    def _round_up(self, value: datetime) -> datetime:
        value = value.astimezone(self.timezone)
        if value.second or value.microsecond:
            value = value.replace(second=0, microsecond=0) + timedelta(minutes=1)
        interval = self.slot_interval_minutes
        minutes = interval * ((value.minute + interval - 1) // interval)
        rounded = value.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=minutes)
        return rounded

    def _at_local_time(self, value: datetime, clock: str) -> datetime:
        hour, minute = (int(part) for part in clock.split(":", 1))
        if hour == 24 and minute == 0:
            return value.astimezone(self.timezone).replace(
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            ) + timedelta(days=1)
        return value.astimezone(self.timezone).replace(
            hour=hour,
            minute=minute,
            second=0,
            microsecond=0,
        )


class FastAPIBookingsDiscoveryProvider:
    """HTTP adapter for the sibling FastAPI Bookings application."""

    def __init__(
        self,
        base_url: str,
        tenant: str | None = None,
        token: str | None = None,
        provider_id: str | None = None,
        timeout_seconds: float = 8.0,
    ) -> None:
        if not base_url.strip():
            raise ValueError("FASTAPI_BOOKINGS_URL is required for the FastAPI booking backend.")
        self.base_url = base_url.rstrip("/")
        self.tenant = tenant
        self.token = token
        self.provider_id = str(provider_id or "").strip()
        self.timeout_seconds = timeout_seconds

    def list_services(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/public/bootstrap")
        services = payload.get("data", {}).get("services", [])
        if not self.provider_id:
            return []
        return [
            {
                "id": str(item["id"]),
                "name": item.get("name", ""),
                "description": item.get("description"),
                "duration_minutes": item.get("duration"),
                "price": item.get("price"),
                "provider_ids": item.get("provider_ids", []),
            }
            for item in services
            if item.get("id") is not None and item.get("active", True)
            and self.provider_id in {str(value) for value in item.get("provider_ids", [])}
        ]

    def search_availability(
        self,
        service_id: str,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        payload = self._request(
            "POST",
            "/api/public/search-availability",
            {
                "service_id": int(service_id),
                "date_from": start.isoformat(),
                "date_to": end.isoformat(),
            },
        )
        slots = payload.get("data", [])
        if not self.provider_id:
            return []
        return [
            {
                "service_id": str(item.get("service", {}).get("id", service_id)),
                "service_name": item.get("service", {}).get("name"),
                "provider_id": item.get("provider", {}).get("id"),
                "provider_name": item.get("provider", {}).get("name"),
                "start_time": item.get("start_time"),
                "end_time": item.get("end_time"),
            }
            for item in slots
            if str(item.get("provider", {}).get("id") or "") == self.provider_id
        ][:limit]

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if self.tenant:
            headers["X-Tenant"] = self.tenant
        if self.token:
            headers["X-Token"] = self.token
        encoded = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            encoded = json.dumps(body).encode("utf-8")
        req = request.Request(
            parse.urljoin(self.base_url + "/", path.lstrip("/")),
            data=encoded,
            headers=headers,
            method=method,
        )
        try:
            with request.urlopen(req, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            raise BookingToolError(f"Booking service returned HTTP {exc.code}.") from exc
        except (error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise BookingToolError("The booking service is temporarily unavailable.") from exc
        if not payload.get("ok", False):
            raise BookingToolError("The booking service could not complete the availability query.")
        return payload


BOOKING_DISCOVERY_TOOL_SCHEMAS = [
    {
        "type": "function",
        "name": "get_current_time",
        "description": "Return the current local business date and time, including timezone.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "list_booking_services",
        "description": "List the customer-visible services currently available to book, with exact service IDs and prices. Duration is included only when it is customer-visible.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_times_today",
        "description": "Return complete appointment start and end times remaining today for one exact service ID. Each result already reserves the service's full configured duration.",
        "parameters": {
            "type": "object",
            "properties": {"service_id": {"type": "string"}},
            "required": ["service_id"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_times_tomorrow",
        "description": "Return complete appointment start and end times tomorrow for one exact service ID. Each result already reserves the service's full configured duration.",
        "parameters": {
            "type": "object",
            "properties": {"service_id": {"type": "string"}},
            "required": ["service_id"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_next_available",
        "description": "Return the next complete appointment time for one exact service ID, optionally after an ISO 8601 timestamp. The result already reserves the service's full configured duration.",
        "parameters": {
            "type": "object",
            "properties": {
                "service_id": {"type": "string"},
                "after": {"type": ["string", "null"]},
            },
            "required": ["service_id", "after"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "check_exact_time",
        "description": "Authoritatively check one exact requested local appointment start for one service, returning the exact result and nearest valid alternatives.",
        "parameters": {
            "type": "object",
            "properties": {
                "service_id": {"type": "string"},
                "start_time": {"type": "string"},
            },
            "required": ["service_id", "start_time"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]

def build_booking_tool_suite(
    provider: BookingDiscoveryProvider,
    account_key: str | None = None,
    now_factory: Callable[[], datetime] | None = None,
    timezone_name: str | None = None,
    min_notice_minutes_loader: Callable[[], int] | None = None,
    max_days_ahead_loader: Callable[[], int] | None = None,
) -> BookingToolSuite:
    return BookingToolSuite(
        provider=provider,
        account_key=account_key,
        now_factory=now_factory,
        timezone_name=timezone_name,
        min_notice_minutes_loader=min_notice_minutes_loader,
        max_days_ahead_loader=max_days_ahead_loader,
    )

