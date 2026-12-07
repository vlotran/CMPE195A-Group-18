"""Nutrient and pH dosing for the shared Pi, through the ESP32 dosing board.

The Pi decides what to dose; the ESP32 runs the pumps and enforces its own
hard limits (see firmware/dosing_esp32). Fail-safes here, on top of the
board's:

- automatic doses only after several out-of-range readings in a row, then a
  mixing wait before the next one
- per-pump 24 h limits for automatic dosing
- latched shutoff (until a user resets it) when a sensor reads something
  impossible, pH moves the wrong way after a dose, doses stop having any
  effect, or pH Up and pH Down start alternating; the board is told to shut
  off too, and the auto user gets a DANGER alert and email
"""

import asyncio
import math
import uuid
from datetime import datetime, timezone
from typing import Optional

from backend.src.config.settings import settings
from backend.src.services.dosing_controller import (
    PUMPS,
    ResponseTracker,
    Streaks,
    Targets,
    WaterReading,
    base_b_shortfall,
    board_outcome,
    choose_action,
    read_water,
)
from backend.src.services.dosing_link import DosingLink, MqttDosingLink
from backend.src.services.email_service import send_email
from backend.src.storage import db_manager
from backend.src.utils.logger import logger

# Fallbacks until the board reports its own settings (firmware defaults)
DEFAULT_FLOW = {"nutrient_b": 0.70, "nutrient_a": 0.70, "ph_down": 0.70, "ph_up": 0.85}
DEFAULT_MAX_DOSE = {"nutrient_b": 10.0, "nutrient_a": 10.0, "ph_down": 5.0, "ph_up": 5.0}
DEFAULT_DAILY_MAX = {"nutrient_b": 60.0, "nutrient_a": 60.0, "ph_down": 30.0, "ph_up": 30.0}

MIN_MANUAL_ML = 0.1
NUTRIENT_GAP_S = 60          # between Base A and Base B, so the concentrates never meet
REPLY_TIMEOUT_S = 15         # extra time allowed beyond the pump's run time
PUMP_ORDER = ("ph_down", "ph_up", "nutrient_a", "nutrient_b")
TERMINAL_EVENTS = {"dosed": "done", "stopped": "stopped", "rejected": "rejected"}


class DosingManager:
    def __init__(self, link_factory=None) -> None:
        self._link_factory = link_factory or (
            lambda: MqttDosingLink(
                settings.mqtt_host, settings.mqtt_port,
                settings.mqtt_username, settings.mqtt_password,
            )
        )
        self._link: Optional[DosingLink] = None
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None          # running dose sequence
        self._current: Optional[dict] = None               # dose on the board right now
        self._waiters: dict[str, asyncio.Future] = {}
        self._background: set[asyncio.Task] = set()
        self._db_order = asyncio.Lock()
        self._streaks = Streaks()
        self._tracker = ResponseTracker()
        self._last_dose_at: Optional[float] = None         # loop time a dose finished
        self._status_text = "Automatic dosing is off"
        self._water = WaterReading(None, None, note="no readings yet")
        self._limit_alerted: set[str] = set()
        self._base_b_alerted: set[str] = set()

    # lifecycle ---------------------------------------------------------
    @property
    def available(self) -> bool:
        return self._link is not None

    def _now(self) -> float:
        return asyncio.get_running_loop().time()

    async def start(self) -> None:
        if not settings.dosing_enabled:
            logger.info("Dosing disabled by DOSING_ENABLED")
            return
        self._link = self._link_factory()
        self._link.start(self._on_event)
        # Never dose the moment the backend starts: wait one mixing period first
        self._last_dose_at = self._now()

    async def stop(self) -> None:
        await self._cancel_sequence()
        if self._link is not None:
            self._link.send({"cmd": "stop"})
            self._link.stop()
            self._link = None

    # state for the dashboard ---------------------------------------------
    async def get_state(self, user_id: int) -> dict:
        state = await db_manager.get_dosing_state()
        board = (self._link.status if self._link else None) or {}
        board_pumps = board.get("pumps") or {}
        totals = await db_manager.get_daily_dose_totals()

        pumps = []
        for pump in PUMP_ORDER:
            info = board_pumps.get(pump, {})
            pumps.append({
                "id": pump,
                "label": PUMPS[pump]["label"],
                "kind": PUMPS[pump]["kind"],
                "flow_ml_s": info.get("flow_ml_s", DEFAULT_FLOW[pump]),
                "max_dose_ml": info.get("max_dose_ml", DEFAULT_MAX_DOSE[pump]),
                "daily_max_ml": info.get("daily_max_ml", DEFAULT_DAILY_MAX[pump]),
                "daily_ml": totals.get(pump, 0.0),
            })

        target_user = state["auto_user_id"] or user_id
        profile = await db_manager.get_active_configuration(target_user)
        targets = None
        if profile:
            targets = {k: profile[k] for k in ("ph_min", "ph_max", "tds_min", "tds_max")}

        board_disabled = board.get("enabled") is False
        shutoff_reason = state["shutoff_reason"] or (
            board.get("disabled_reason") if board_disabled else None
        )
        auto_on = state["auto_ph"] or state["auto_nutrients"]
        return {
            "available": self.available,
            "block_reason": "" if self.available else (
                "Dosing is turned off on the Pi. Set DOSING_ENABLED=True in .env to use it."
            ),
            "online": bool(self._link and self._link.online),
            "board": {
                "enabled": board.get("enabled"),
                "pumping": board.get("pumping"),
                "uptime_s": board.get("uptime_s"),
                "rssi": board.get("rssi"),
                "firmware": board.get("fw"),
            } if board else None,
            "auto": {
                "ph": state["auto_ph"],
                "nutrients": state["auto_nutrients"],
                "user_id": state["auto_user_id"],
                "yours": state["auto_user_id"] == user_id,
                "available": not settings.use_mock_sensors,
                "block_reason": (
                    "Automatic dosing can't run on mock sensor readings."
                    if settings.use_mock_sensors else ""
                ),
                "status": self._status_text if auto_on else "Automatic dosing is off",
                "ph_step_ml": settings.dosing_ph_step_ml,
                "nutrient_step_ml": settings.dosing_nutrient_step_ml,
                "mix_wait_minutes": settings.dosing_mix_wait_minutes,
            },
            "shutoff": {
                "active": state["shutoff"] or board_disabled,
                "reason": shutoff_reason,
                "at": state["shutoff_at"],
            },
            "busy": self._busy,
            "current": dict(self._current) if self._current else None,
            "water": {"ph": self._water.ph, "tds": self._water.tds},
            "targets": targets,
            "pumps": pumps,
            "base_b_shortfall": await self._base_b_shortfall(),
            "recent": await db_manager.get_recent_doses(8),
        }

    @property
    def _busy(self) -> bool:
        return self._task is not None and not self._task.done()

    # user actions ------------------------------------------------------
    def _require_ready(self, state: dict) -> None:
        if not self.available:
            raise RuntimeError("Dosing is turned off on the Pi (DOSING_ENABLED).")
        if state["shutoff"]:
            raise RuntimeError("Dosing is shut off. Reset it before dosing again.")
        if not self._link.online:
            raise RuntimeError("The dosing board is offline.")
        if self._busy:
            raise RuntimeError("A dose is already running.")

    async def manual_dose(self, pump: str, ml: float, user_id: int) -> None:
        if pump not in PUMPS and pump != "nutrients":
            raise ValueError("Unknown pump")
        async with self._lock:
            state = await db_manager.get_dosing_state()
            self._require_ready(state)
            pumps = ["nutrient_a", "nutrient_b"] if pump == "nutrients" else [pump]
            for p in pumps:
                limit = self._max_dose(p)
                if not (math.isfinite(ml) and MIN_MANUAL_ML <= ml <= limit):
                    raise ValueError(
                        f"{PUMPS[p]['label']} dose must be {MIN_MANUAL_ML}-{limit:g} mL"
                    )
            # The user changed the water, so the pending automatic check no longer applies
            self._tracker.pending = None
            self._streaks.reset()
            self._start_sequence([(p, ml) for p in pumps], "manual", user_id)

    async def stop_now(self) -> None:
        await self._cancel_sequence()
        if self._link is not None:
            self._link.send({"cmd": "stop"})

    async def set_automatic(self, ph: bool, nutrients: bool, user_id: int) -> None:
        async with self._lock:
            if (ph or nutrients):
                if not self.available:
                    raise RuntimeError("Dosing is turned off on the Pi (DOSING_ENABLED).")
                if settings.use_mock_sensors:
                    raise RuntimeError("Automatic dosing can't run on mock sensor readings.")
                profile = await db_manager.get_active_configuration(user_id)
                if profile is None:
                    raise RuntimeError("Choose an active profile before turning on automatic dosing.")
                Targets.from_profile(profile)   # raises ValueError if the ranges are unusable
            state = await db_manager.get_dosing_state()
            newly_on = (ph and not state["auto_ph"]) or (nutrients and not state["auto_nutrients"])
            await db_manager.update_dosing_state({
                "auto_ph": ph,
                "auto_nutrients": nutrients,
                "auto_user_id": user_id if (ph or nutrients) else None,
            })
            if newly_on or state["auto_user_id"] != user_id:
                self._streaks.reset()
                self._tracker.reset()
                self._limit_alerted.clear()

    async def reset_shutoff(self) -> None:
        async with self._lock:
            await db_manager.update_dosing_state(
                {"shutoff": False, "shutoff_reason": None, "shutoff_at": None}
            )
            if self._link is not None:
                self._link.send({"cmd": "enable", "on": True})
            self._streaks.reset()
            self._tracker.reset()
            self._limit_alerted.clear()
            # Give the water a full mixing period before automatic dosing acts again
            self._last_dose_at = self._now()
            logger.warning("Dosing shutoff reset by a user")

    # automatic control (called once per sensor cycle) --------------------
    async def evaluate(self, readings: dict) -> None:
        if not self.available:
            return
        async with self._lock:
            try:
                await self._evaluate(readings)
            except Exception as exc:     # never break the sensor loop
                logger.error(f"Automatic dosing evaluation failed: {exc}")

    async def _evaluate(self, readings: dict) -> None:
        state = await db_manager.get_dosing_state()
        board = self._link.status or {}

        # Keep the board's own shutoff in step with ours
        if state["shutoff"] and board.get("enabled") is True:
            self._link.send({"cmd": "enable", "on": False, "reason": (state["shutoff_reason"] or "")[:120]})

        water = read_water(readings)
        self._water = water

        if not (state["auto_ph"] or state["auto_nutrients"]):
            self._streaks.reset()
            return
        if state["shutoff"]:
            self._status_text = "Shut off: " + (state["shutoff_reason"] or "")
            return
        if settings.use_mock_sensors:
            self._status_text = "Paused: mock sensor readings"
            return
        if water.fault:
            await self._shutoff(water.fault, state["auto_user_id"])
            return

        profile = await db_manager.get_active_configuration(state["auto_user_id"])
        try:
            if profile is None:
                raise ValueError("no active profile")
            targets = Targets.from_profile(profile)
        except (KeyError, TypeError, ValueError) as exc:
            logger.error(f"Automatic dosing turned off: {exc}")
            await db_manager.update_dosing_state(
                {"auto_ph": False, "auto_nutrients": False, "auto_user_id": None}
            )
            return

        if self._busy:
            self._status_text = "Dosing..."
            return

        now = self._now()
        wait_s = settings.dosing_mix_wait_minutes * 60
        if self._last_dose_at is not None and now - self._last_dose_at < wait_s:
            left = math.ceil((wait_s - (now - self._last_dose_at)) / 60)
            self._status_text = f"Mixing, next check in about {left} min"
            self._streaks.reset()
            return

        reason = self._tracker.check(water)
        if reason:
            await self._shutoff(reason, state["auto_user_id"])
            return

        want_nutrients = state["auto_nutrients"]
        paused_note = ""
        if want_nutrients:
            shortfall = await self._base_b_shortfall()
            if shortfall and not shortfall["certain"] and await self._settle_base_b_from_board(shortfall):
                shortfall = await self._base_b_shortfall()
            if shortfall and shortfall["certain"]:
                # The board reported exactly what went in, so fill the gap now
                ml = min(shortfall["ml"], self._max_dose("nutrient_b"))
                if not self._link.online:
                    self._status_text = "Base B is short, but the dosing board is offline"
                    return
                if await self._over_auto_limit([("nutrient_b", ml)], state["auto_user_id"]):
                    return
                self._status_text = f"Adding {ml:g} mL Base B to match Base A"
                self._start_sequence([("nutrient_b", ml)], "auto", state["auto_user_id"])
                return
            if shortfall:
                # Unknown whether Base B went in: never guess, ask the user
                want_nutrients = False
                paused_note = "Nutrients paused until you check Base B. "
                key = ",".join(shortfall["dose_ids"])
                if key not in self._base_b_alerted:
                    self._base_b_alerted.add(key)
                    await self._alert(
                        state["auto_user_id"], "warning",
                        "Automatic nutrients paused: Base B may not have been added after "
                        "Base A. Check whether the Base B bottle went down, then choose "
                        "\"Base B was added\" or \"Add Base B now\" on the dashboard.",
                    )

        self._streaks.update(water, targets)
        action, why = choose_action(
            water, targets, self._streaks,
            want_ph=state["auto_ph"], want_nutrients=want_nutrients,
            confirm=max(1, settings.dosing_confirm_readings),
        )
        if water.note and action is None and "range" not in why:
            why = f"{why} ({water.note})"
        why = paused_note + why
        self._status_text = why
        if action is None:
            return
        if not self._link.online:
            self._status_text = f"{why}, but the dosing board is offline"
            return

        overshoot = self._tracker.overshoot(action, now)
        if overshoot:
            await self._shutoff(overshoot, state["auto_user_id"])
            return

        if action == "nutrients":
            steps = [("nutrient_a", settings.dosing_nutrient_step_ml),
                     ("nutrient_b", settings.dosing_nutrient_step_ml)]
            before = water.tds
        else:
            steps = [(action, settings.dosing_ph_step_ml)]
            before = water.ph

        if await self._over_auto_limit(steps, state["auto_user_id"]):
            return

        self._tracker.record(action, before, now)
        self._streaks.reset()
        self._status_text = f"Dosing: {why}"
        self._start_sequence(steps, "auto", state["auto_user_id"])

    async def _over_auto_limit(self, steps: list, user_id: Optional[int]) -> bool:
        """True (and pauses with a warning) if these steps would pass a 24 h automatic limit."""
        totals = await db_manager.get_daily_dose_totals(source="auto")
        for pump, ml in steps:
            cap = (settings.dosing_nutrient_daily_max_ml if PUMPS[pump]["kind"] == "nutrient"
                   else settings.dosing_ph_daily_max_ml)
            if totals.get(pump, 0.0) + ml > cap:
                self._status_text = (
                    f"Paused: automatic {PUMPS[pump]['label']} reached its 24 h limit ({cap:g} mL)"
                )
                if pump not in self._limit_alerted:
                    self._limit_alerted.add(pump)
                    await self._alert(
                        user_id, "warning",
                        f"Automatic dosing paused: {PUMPS[pump]['label']} reached its "
                        f"24 h limit of {cap:g} mL. Check the reservoir.",
                    )
                return True
        self._limit_alerted.clear()
        return False

    async def _base_b_shortfall(self) -> Optional[dict]:
        """Missing Base B from the last pair; None while a pair is still running."""
        if self._busy:
            return None
        return base_b_shortfall(await db_manager.get_nutrient_doses())

    async def _settle_base_b_from_board(self, shortfall: dict) -> bool:
        """Use the board's Base B total to settle an unknown Base B dose.

        Only for a single unknown dose that is still the latest Base B, so a
        later Base B can't be mistaken for it. True if the dose log changed.
        """
        if not (self._link and self._link.online) or len(shortfall["dose_ids"]) != 1:
            return False
        rows = await db_manager.get_nutrient_doses()
        latest_b = next((r for r in rows if r["pump"] == "nutrient_b"), None)
        if latest_b is None or latest_b["dose_id"] != shortfall["dose_ids"][0]:
            return False
        outcome = board_outcome(latest_b, self._link.status)
        if outcome is None:
            return False
        status, delivered = outcome
        await db_manager.update_dose(
            latest_b["dose_id"], status, delivered,
            f"settled from the board's Base B total ({delivered:g} mL pumped)",
        )
        logger.info(f"Base B dose {latest_b['dose_id']} settled from the board total: "
                    f"{delivered:g} of {latest_b['requested_ml']:g} mL")
        return True

    async def confirm_base_b_added(self) -> None:
        """A user saw the Base B bottle go down: record the unconfirmed Base B as added."""
        async with self._lock:
            shortfall = await self._base_b_shortfall()
            if shortfall is None or shortfall["certain"]:
                raise RuntimeError("There is no unconfirmed Base B dose to mark as added.")
            await db_manager.confirm_doses_added(shortfall["dose_ids"])
            logger.info(f"Base B doses {shortfall['dose_ids']} confirmed as added by a user")

    # dose execution ----------------------------------------------------
    def _max_dose(self, pump: str) -> float:
        info = ((self._link.status or {}).get("pumps") or {}).get(pump, {}) if self._link else {}
        return float(info.get("max_dose_ml", DEFAULT_MAX_DOSE[pump]))

    def _flow(self, pump: str) -> float:
        info = ((self._link.status or {}).get("pumps") or {}).get(pump, {}) if self._link else {}
        return float(info.get("flow_ml_s", DEFAULT_FLOW[pump]))

    def _start_sequence(self, steps: list, source: str, user_id: Optional[int]) -> None:
        water = self._water
        self._task = asyncio.create_task(self._run_sequence(steps, source, user_id, water))

    async def _run_sequence(self, steps, source, user_id, water) -> None:
        try:
            for i, (pump, ml) in enumerate(steps):
                if i:
                    await asyncio.sleep(NUTRIENT_GAP_S)
                status = await self._dose(pump, ml, source, user_id, water)
                if status != "done":
                    if i == 0 and source == "auto":
                        # nothing went in, so there is no effect to check later
                        self._tracker.pending = None
                    break      # never dose Base B if Base A didn't go through
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(f"Dose sequence failed: {exc}")
        finally:
            self._last_dose_at = self._now()

    async def _dose(self, pump, ml, source, user_id, water) -> str:
        dose_id = uuid.uuid4().hex[:12]
        board = (self._link.status if self._link else None) or {}
        board_pump = (board.get("pumps") or {}).get(pump) or {}
        await db_manager.log_dose({
            "dose_id": dose_id, "pump": pump, "requested_ml": round(ml, 2),
            "source": source, "user_id": user_id,
            "ph_before": water.ph, "tds_before": water.tds,
            "board_ml_before": _as_float(board_pump.get("daily_ml")),
            "board_uptime_before": _as_float(board.get("uptime_s")),
        })
        future = asyncio.get_running_loop().create_future()
        self._waiters[dose_id] = future
        self._current = {"dose_id": dose_id, "pump": pump, "label": PUMPS[pump]["label"],
                         "ml": round(ml, 2), "source": source, "state": "sent"}
        logger.info(f"Dosing {ml:.2f} mL {PUMPS[pump]['label']} ({source})")
        try:
            if not self._link.send({"cmd": "dose", "id": dose_id, "pump": pump, "ml": round(ml, 2)}):
                await db_manager.update_dose(dose_id, "no_reply", reason="not connected to the board")
                return "no_reply"
            timeout = ml / max(self._flow(pump), 0.05) + REPLY_TIMEOUT_S
            try:
                result = await asyncio.wait_for(future, timeout)
            except asyncio.TimeoutError:
                await db_manager.update_dose(dose_id, "no_reply", reason="no reply from the board")
                logger.error(f"No reply from the dosing board for dose {dose_id}")
                return "no_reply"
            # _on_event already saved the outcome to the dose log
            return TERMINAL_EVENTS[result["event"]]
        finally:
            self._waiters.pop(dose_id, None)
            self._current = None

    def _on_event(self, data: dict) -> None:
        """Board event (runs on the event loop thread)."""
        kind = data.get("event")
        dose_id = data.get("id") or None
        if dose_id and kind == "started":
            if self._current and self._current["dose_id"] == dose_id:
                self._current["state"] = "running"
            self._spawn(self._ordered(db_manager.update_dose(dose_id, "running")))
        elif dose_id and kind in TERMINAL_EVENTS:
            # Saved even when nobody waits any more (a stopped or timed-out dose)
            status = TERMINAL_EVENTS[kind]
            delivered = 0.0 if status == "rejected" else _as_float(data.get("ml"))
            self._spawn(self._ordered(
                db_manager.update_dose(dose_id, status, delivered, data.get("reason") or None)
            ))
            if status == "rejected":
                logger.warning(f"Dosing board rejected dose: {data.get('reason')}")
            future = self._waiters.get(dose_id)
            if future is not None and not future.done():
                future.set_result(data)
        elif kind in ("disabled", "enabled"):
            logger.warning(f"Dosing board {kind}: {data.get('reason', '')}")
        elif kind == "rejected":
            logger.warning(f"Dosing board rejected a command: {data.get('reason')}")

    async def _cancel_sequence(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    # fail-safes --------------------------------------------------------
    async def _shutoff(self, reason: str, user_id: Optional[int]) -> None:
        logger.error(f"DOSING SHUT OFF: {reason}")
        await db_manager.update_dosing_state({
            "shutoff": True,
            "shutoff_reason": reason,
            "shutoff_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        })
        await self._cancel_sequence()
        if self._link is not None:
            self._link.send({"cmd": "stop"})
            self._link.send({"cmd": "enable", "on": False, "reason": reason[:120]})
        self._streaks.reset()
        self._tracker.reset()
        self._status_text = "Shut off: " + reason
        await self._alert(user_id, "danger", f"Dosing shut off: {reason}")

    async def _alert(self, user_id: Optional[int], severity: str, message: str) -> None:
        if user_id is None:
            return
        try:
            await db_manager.create_alert({
                "user_id": user_id, "alert_type": "dosing", "sensor_type": "dosing",
                "message": message, "severity": severity,
            })
        except Exception as exc:
            logger.error(f"Could not record dosing alert: {exc}")
        if severity == "danger" and settings.smtp_username:
            self._spawn(self._email(user_id, message))

    async def _email(self, user_id: int, message: str) -> None:
        try:
            to = await db_manager.get_user_email(user_id)
            if to:
                await send_email(to, "Dosing shut off", message + "\n\nReset it from the dashboard once the problem is fixed.")
        except Exception as exc:
            logger.error(f"Could not email dosing alert: {exc}")

    async def _ordered(self, coro) -> None:
        """Run dose-log writes in the order the board's events arrived."""
        async with self._db_order:
            await coro

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)


def _as_float(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


dosing_manager = DosingManager()
