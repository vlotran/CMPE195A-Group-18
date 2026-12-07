"""Hardware-independent rules for automatic pH and nutrient dosing.

The dosing manager feeds each sensor cycle through these functions and acts
on the result. Keeping the rules here, with no MQTT or database access, lets
the tests cover every fail-safe without hardware.
"""

from dataclasses import dataclass, field
import math
from typing import Mapping, Optional


# Pump ids match the ESP32 firmware (firmware/dosing_esp32)
PUMPS = {
    "nutrient_a": {"label": "Base A", "kind": "nutrient"},
    "nutrient_b": {"label": "Base B", "kind": "nutrient"},
    "ph_down": {"label": "pH Down", "kind": "ph"},
    "ph_up": {"label": "pH Up", "kind": "ph"},
}

# Readings outside these ranges mean a sensor fault, not water that needs
# fixing, so automatic dosing shuts off instead of acting on them
PH_PLAUSIBLE = (3.0, 10.0)
TDS_PLAUSIBLE_MAX = 1000.0   # the TDS board reads up to about 1000 ppm
TDS_IN_WATER_MIN = 5.0       # below this the probe is probably out of the water

# Response check after an automatic dose has had time to mix
PH_MIN_EFFECT = 0.05         # smaller moves count as "no effect"
PH_WRONG_WAY = 0.2           # moving this far the wrong way = bottles swapped?
TDS_MIN_EFFECT = 5.0         # ppm
NO_EFFECT_LIMIT = 3          # doses in a row with no effect before shutting off

# pH Up soon after pH Down (or the reverse) means the doses overshoot
OVERSHOOT_WINDOW_S = 60 * 60


@dataclass(frozen=True)
class Targets:
    ph_min: float
    ph_max: float
    tds_min: float
    tds_max: float

    @classmethod
    def from_profile(cls, profile: Mapping) -> "Targets":
        values = {k: float(profile[k]) for k in ("ph_min", "ph_max", "tds_min", "tds_max")}
        if not all(math.isfinite(v) for v in values.values()):
            raise ValueError("Profile dosing ranges must be numbers")
        if values["ph_min"] >= values["ph_max"] or values["tds_min"] >= values["tds_max"]:
            raise ValueError("Profile minimum must be below its maximum")
        return cls(**values)


@dataclass(frozen=True)
class WaterReading:
    ph: Optional[float]          # None = no usable reading this cycle
    tds: Optional[float]
    fault: Optional[str] = None  # set when a reading is physically implausible
    note: str = ""               # why a value is missing, for the status line


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def read_water(readings: Mapping[str, Mapping]) -> WaterReading:
    """Pull pH and TDS out of one sensor cycle and flag impossible values."""
    notes = []
    ph = tds = None

    ph_data = readings.get("ph") or {}
    if ph_data.get("status") == "ok":
        ph = _number(ph_data.get("ph"))
        if ph is not None and (not math.isfinite(ph) or not PH_PLAUSIBLE[0] <= ph <= PH_PLAUSIBLE[1]):
            return WaterReading(None, None, fault=f"pH sensor read {ph}, outside {PH_PLAUSIBLE[0]:g}-{PH_PLAUSIBLE[1]:g}. Check the probe.")
    if ph is None:
        notes.append("no pH reading")

    ec_data = readings.get("ec") or {}
    if ec_data.get("status") == "ok":
        tds = _number(ec_data.get("tds_ppm"))
        if tds is not None and (not math.isfinite(tds) or tds < 0 or tds > TDS_PLAUSIBLE_MAX):
            return WaterReading(None, None, fault=f"TDS sensor read {tds} ppm, outside 0-{TDS_PLAUSIBLE_MAX:g}. Check the probe.")
        if tds is not None and tds < TDS_IN_WATER_MIN:
            notes.append("TDS near 0, is the probe in the water?")
            tds = None
    if tds is None and not any("TDS" in n for n in notes):
        notes.append("no TDS reading")

    return WaterReading(ph, tds, note="; ".join(notes))


@dataclass
class Streaks:
    """Readings in a row on the wrong side of each range edge."""
    ph_high: int = 0
    ph_low: int = 0
    tds_low: int = 0

    def update(self, water: WaterReading, targets: Targets) -> None:
        if water.ph is None:
            self.ph_high = self.ph_low = 0
        else:
            self.ph_high = self.ph_high + 1 if water.ph > targets.ph_max else 0
            self.ph_low = self.ph_low + 1 if water.ph < targets.ph_min else 0
        if water.tds is None:
            self.tds_low = 0
        else:
            self.tds_low = self.tds_low + 1 if water.tds < targets.tds_min else 0

    def reset(self) -> None:
        self.ph_high = self.ph_low = self.tds_low = 0


def choose_action(
    water: WaterReading,
    targets: Targets,
    streaks: Streaks,
    *,
    want_ph: bool,
    want_nutrients: bool,
    confirm: int,
) -> tuple[Optional[str], str]:
    """Return (action, explanation). Action is "nutrients", "ph_down", "ph_up" or None.

    Nutrients come first: they shift pH, so pH is corrected after EC is right.
    """
    if want_nutrients and water.tds is not None and water.tds < targets.tds_min:
        if streaks.tds_low >= confirm:
            return "nutrients", f"TDS {water.tds:.0f} ppm is below {targets.tds_min:.0f}"
        return None, f"TDS low, confirming ({streaks.tds_low}/{confirm})"

    if want_ph and water.ph is not None:
        if water.ph > targets.ph_max:
            if streaks.ph_high >= confirm:
                return "ph_down", f"pH {water.ph:.2f} is above {targets.ph_max:.2f}"
            return None, f"pH high, confirming ({streaks.ph_high}/{confirm})"
        if water.ph < targets.ph_min:
            if streaks.ph_low >= confirm:
                return "ph_up", f"pH {water.ph:.2f} is below {targets.ph_min:.2f}"
            return None, f"pH low, confirming ({streaks.ph_low}/{confirm})"

    parts = []
    if want_ph:
        parts.append("pH in range" if water.ph is not None else "waiting for a pH reading")
    if want_nutrients:
        if water.tds is None:
            parts.append("waiting for a TDS reading")
        elif water.tds > targets.tds_max:
            # dosing can only add nutrients; too strong needs fresh water
            parts.append(f"TDS {water.tds:.0f} ppm is above {targets.tds_max:.0f}, top up with water")
        else:
            parts.append("TDS in range")
    return None, ", ".join(parts) or "automatic dosing is off"


def judge_response(action: str, before: float, after: float) -> str:
    """How the water responded to an automatic dose: "ok", "no_effect" or "wrong_way"."""
    change = after - before
    if action == "ph_down":
        if change >= PH_WRONG_WAY:
            return "wrong_way"
        return "ok" if change <= -PH_MIN_EFFECT else "no_effect"
    if action == "ph_up":
        if change <= -PH_WRONG_WAY:
            return "wrong_way"
        return "ok" if change >= PH_MIN_EFFECT else "no_effect"
    if action == "nutrients":
        return "ok" if change >= TDS_MIN_EFFECT else "no_effect"
    raise ValueError(f"Unknown action: {action}")


@dataclass
class PendingCheck:
    """An automatic dose whose effect is checked after the mixing wait."""
    action: str
    before: float
    dosed_at: float   # monotonic seconds
    ml: float = 0.0   # mL per pump (for nutrients: each of Base A and Base B)


@dataclass
class ResponseTracker:
    """Fail-safes that look at what earlier automatic doses actually did."""
    pending: Optional[PendingCheck] = None
    no_effect: dict = field(default_factory=lambda: {"ph": 0, "nutrients": 0})
    last_ph_action: Optional[tuple[str, float]] = None   # (action, monotonic time)
    # A dose that worked: (action, ml, before, after), saved by the manager to learn dose sizes
    learned: Optional[tuple[str, float, float, float]] = None

    def check(self, water: WaterReading) -> Optional[str]:
        """Judge the pending dose against this reading. Returns a shutoff reason or None."""
        if self.pending is None:
            return None
        p = self.pending
        after = water.tds if p.action == "nutrients" else water.ph
        if after is None:
            return None            # keep waiting for a reading
        self.pending = None
        loop = "nutrients" if p.action == "nutrients" else "ph"
        verdict = judge_response(p.action, p.before, after)
        if verdict == "wrong_way":
            label = PUMPS[p.action]["label"]
            return (f"pH moved the wrong way after {label} ({p.before:.2f} to {after:.2f}). "
                    "Check that the pH Up and pH Down bottles are not swapped.")
        if verdict == "no_effect":
            self.no_effect[loop] += 1
            if self.no_effect[loop] >= NO_EFFECT_LIMIT:
                what = "TDS" if loop == "nutrients" else "pH"
                return (f"{what} did not change after {NO_EFFECT_LIMIT} automatic doses in a row. "
                        "Check the bottle levels, tubing and probe.")
        else:
            self.no_effect[loop] = 0
            if p.ml > 0:
                self.learned = (p.action, p.ml, p.before, after)
        return None

    def overshoot(self, action: str, now: float) -> Optional[str]:
        """Shut off if pH needs the opposite correction soon after the last one."""
        if action not in ("ph_up", "ph_down") or self.last_ph_action is None:
            return None
        last, when = self.last_ph_action
        if last != action and now - when < OVERSHOOT_WINDOW_S:
            return (f"pH needed {PUMPS[action]['label']} within an hour of {PUMPS[last]['label']}, "
                    "so the doses are overshooting. Lower DOSING_PH_STEP_ML or widen the pH range.")
        return None

    def record(self, action: str, before: float, now: float, ml: float = 0.0) -> None:
        self.pending = PendingCheck(action, before, now, ml)
        if action in ("ph_up", "ph_down"):
            self.last_ph_action = (action, now)

    def reset(self) -> None:
        self.pending = None
        self.no_effect = {"ph": 0, "nutrients": 0}
        self.last_ph_action = None


# Proportional dose size --------------------------------------------------
# Each automatic dose that worked teaches how much 1 mL moves the reading.
# Fewer samples than this and the fixed step is used.
MIN_RESPONSE_SAMPLES = 2


def effect_per_ml(samples: list[Mapping]) -> Optional[float]:
    """Typical change per mL from earlier doses that worked, or None if too few.

    samples: rows with ml, before and after for one action. The median keeps
    one odd reading (a probe glitch, a water top-up) from skewing the size.
    """
    per_ml = sorted(abs(s["after"] - s["before"]) / s["ml"]
                    for s in samples if s.get("ml") and s["ml"] > 0)
    if len(per_ml) < MIN_RESPONSE_SAMPLES:
        return None
    mid = len(per_ml) // 2
    value = per_ml[mid] if len(per_ml) % 2 else (per_ml[mid - 1] + per_ml[mid]) / 2
    return value if value > 0 else None


def dose_size(action: str, water: WaterReading, targets: Targets, per_ml: Optional[float],
              *, step: float, fraction: float, largest: float) -> float:
    """mL per pump for one automatic dose.

    Aims to close `fraction` of the gap to the middle of the target range,
    using what earlier doses did per mL. Never below half the fixed step or
    above `largest`; the fixed step when there's nothing to learn from yet.
    """
    if per_ml is None:
        return min(step, largest)
    if action == "nutrients":
        gap = (targets.tds_min + targets.tds_max) / 2 - (water.tds or 0)
    else:
        gap = abs((targets.ph_min + targets.ph_max) / 2 - (water.ph or 0))
    ml = fraction * max(gap, 0.0) / per_ml
    return round(min(max(ml, step / 2), largest), 1)


# Statuses where the board pumped all or part of a dose
DELIVERED = {"done", "stopped"}
# Statuses where nobody knows yet whether the board pumped it
UNCERTAIN = {"sent", "running", "no_reply"}


def nutrient_imbalance(rows: list[Mapping]) -> Optional[dict]:
    """Which of Base A / Base B is behind, and by how much, or None if even.

    Base A and Base B should go in equal amounts. `rows` are recent Base A and
    Base B dose-log rows, newest first (db_manager.get_nutrient_doses). Base B
    rows before the first Base A are skipped: their Base A is too old to count. Returns {"pump", "label", "ml", "certain", "dose_ids"} for the pump
    that is behind. Doses nobody knows the outcome of count as nothing pumped:
    on the side that is ahead that can only make the gap smaller than it
    really is, so filling it stays safe; on the side that is behind they make
    the gap uncertain (dose_ids lists them) and nothing should be added
    without asking.
    """
    ordered = list(reversed(rows))
    while ordered and ordered[0]["pump"] == "nutrient_b":
        ordered.pop(0)

    def delivered(r) -> float:
        if r["status"] not in DELIVERED:
            return 0.0
        value = r.get("delivered_ml")
        return float(value if value is not None else r["requested_ml"])

    totals = {"nutrient_a": 0.0, "nutrient_b": 0.0}
    unknown: dict[str, list] = {"nutrient_a": [], "nutrient_b": []}
    for r in ordered:
        totals[r["pump"]] += delivered(r)
        if r["status"] in UNCERTAIN:
            unknown[r["pump"]].append(r["dose_id"])

    gap = round(totals["nutrient_a"] - totals["nutrient_b"], 2)
    if abs(gap) < 0.1:
        return None
    behind = "nutrient_b" if gap > 0 else "nutrient_a"
    ids = unknown[behind]
    return {"pump": behind, "label": PUMPS[behind]["label"], "ml": abs(gap),
            "certain": not ids, "dose_ids": ids}


def board_outcome(row: Mapping, board: Optional[Mapping]) -> Optional[tuple[str, float]]:
    """What the board's own 24 h total says about a dose whose result never arrived.

    The ESP32 adds every dose it pumps to a per-pump total that survives
    reboots, and reports it in each status message. Comparing that total with
    the one recorded when the dose was sent shows how much actually went in.
    Returns (status, delivered_ml), or None when the totals can't be compared:
    nothing was recorded, the status is from before the dose, the pump is
    running, or the total went down (24 h reset) or rose by more than the dose.
    """
    before = row.get("board_ml_before")
    uptime_before = row.get("board_uptime_before")
    board = board or {}
    now_ml = ((board.get("pumps") or {}).get(row["pump"]) or {}).get("daily_ml")
    uptime_now = board.get("uptime_s")
    if None in (before, uptime_before, now_ml, uptime_now):
        return None
    if (board.get("pumping") or "none") != "none":
        return None
    if float(uptime_now) == float(uptime_before):
        return None     # still the status from when the dose was sent
    requested = float(row["requested_ml"])
    change = round(float(now_ml) - float(before), 2)
    if change < -0.05 or change > requested + 0.1:
        return None
    delivered = round(max(0.0, min(change, requested)), 2)
    return ("done" if delivered >= requested - 0.1 else "stopped"), delivered
