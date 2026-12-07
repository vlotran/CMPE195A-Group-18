"""Tests for the dosing manager: automatic dosing, fail-safes and manual doses.

A fake link stands in for MQTT and the ESP32: it answers each dose command
with "started" and "dosed" (or "rejected") the way the board does.
"""

import asyncio

import aiosqlite

import pytest
import pytest_asyncio

from backend.src.config.settings import settings
from backend.src.services import dosing_manager as dm_module
from backend.src.services.dosing_manager import DosingManager
from backend.src.storage import db_manager


class FakeLink:
    def __init__(self, reject=None):
        self.reject_pumps = set()     # reject only these pumps
        self.online = True
        self.status = {"enabled": True, "pumps": {}}
        self.sent = []
        self.reject = reject          # reason string -> reject every dose
        self.hold = False             # True -> accept doses but never answer (pump "running")
        self._on_event = None

    def start(self, on_event):
        self._on_event = on_event

    def stop(self):
        pass

    def send(self, command):
        self.sent.append(command)
        if command["cmd"] == "dose" and self.hold:
            pass
        elif command["cmd"] == "dose":
            loop = asyncio.get_running_loop()
            base = {"id": command["id"], "pump": command["pump"]}
            if self.reject or command["pump"] in self.reject_pumps:
                loop.call_soon(self._on_event, {**base, "event": "rejected",
                                                "reason": self.reject or "test"})
            else:
                loop.call_soon(self._on_event, {**base, "event": "started", "ml": command["ml"]})
                loop.call_soon(self._on_event, {**base, "event": "dosed", "ml": command["ml"]})
        elif command["cmd"] == "enable":
            self.status["enabled"] = command["on"]
        return True

    def doses(self):
        return [(c["pump"], c["ml"]) for c in self.sent if c["cmd"] == "dose"]


@pytest_asyncio.fixture
async def setup(tmp_path, monkeypatch):
    db_manager.db_path = str(tmp_path / "dosing-test.db")
    await db_manager.initialize()
    monkeypatch.setattr(settings, "dosing_enabled", True)
    monkeypatch.setattr(settings, "use_mock_sensors", False)
    monkeypatch.setattr(settings, "dosing_mix_wait_minutes", 0)
    monkeypatch.setattr(settings, "dosing_confirm_readings", 1)
    monkeypatch.setattr(dm_module, "NUTRIENT_GAP_S", 0)

    user_id = await db_manager.create_user("Dose Tester", "dose@example.com", "x")
    await db_manager.seed_user_profiles(user_id)
    profile = await db_manager.get_active_configuration(user_id)

    link = FakeLink()
    manager = DosingManager(link_factory=lambda: link)
    await manager.start()
    manager._last_dose_at = None          # skip the start-up mixing wait
    yield manager, link, user_id, profile
    await manager.stop()


def water(ph, tds):
    return {"ph": {"status": "ok", "ph": ph}, "ec": {"status": "ok", "tds_ppm": tds}}


def in_range(profile):
    return (profile["ph_min"] + profile["ph_max"]) / 2, (profile["tds_min"] + profile["tds_max"]) / 2


async def settle(manager):
    if manager._task is not None:
        await manager._task
    for _ in range(5):                   # let the dose-log writes finish
        await asyncio.sleep(0)
    await asyncio.gather(*manager._background)


@pytest.mark.asyncio
async def test_high_ph_doses_ph_down(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await manager.set_automatic(ph=True, nutrients=False, user_id=user_id)

    await manager.evaluate(water(profile["ph_max"] + 0.5, tds))
    await settle(manager)

    assert link.doses() == [("ph_down", settings.dosing_ph_step_ml)]
    recent = await db_manager.get_recent_doses()
    assert recent[0]["status"] == "done" and recent[0]["source"] == "auto"


@pytest.mark.asyncio
async def test_low_tds_doses_base_a_then_base_b(setup):
    manager, link, user_id, profile = setup
    await manager.set_automatic(ph=True, nutrients=True, user_id=user_id)

    await manager.evaluate(water(profile["ph_max"] + 0.5, profile["tds_min"] - 100))
    await settle(manager)

    step = settings.dosing_nutrient_step_ml
    assert link.doses() == [("nutrient_a", step), ("nutrient_b", step)]


@pytest.mark.asyncio
async def test_nothing_happens_when_automatic_is_off(setup):
    manager, link, _user_id, profile = setup
    await manager.evaluate(water(profile["ph_max"] + 1, profile["tds_min"] - 100))
    assert link.doses() == []


@pytest.mark.asyncio
async def test_impossible_reading_shuts_off_and_alerts(setup):
    manager, link, user_id, profile = setup
    await manager.set_automatic(ph=True, nutrients=True, user_id=user_id)

    await manager.evaluate(water(12.0, 700))

    state = await db_manager.get_dosing_state()
    assert state["shutoff"] is True and "pH sensor" in state["shutoff_reason"]
    enables = [c for c in link.sent if c["cmd"] == "enable"]
    assert enables and enables[-1]["on"] is False
    alerts = await db_manager.get_alerts(user_id)
    assert any(a["alert_type"] == "dosing" and a["severity"] == "danger" for a in alerts)

    # stays off: no more automatic or manual doses until someone resets it
    await manager.evaluate(water(profile["ph_max"] + 1, 700))
    assert link.doses() == []
    with pytest.raises(RuntimeError):
        await manager.manual_dose("ph_down", 1.0, user_id)


@pytest.mark.asyncio
async def test_ph_moving_the_wrong_way_shuts_off(setup):
    manager, link, user_id, profile = setup
    _ph, tds = in_range(profile)
    high = profile["ph_max"] + 0.5
    await manager.set_automatic(ph=True, nutrients=False, user_id=user_id)

    await manager.evaluate(water(high, tds))
    await settle(manager)
    await manager.evaluate(water(high + 0.4, tds))   # pH Down made it go UP

    state = await db_manager.get_dosing_state()
    assert state["shutoff"] is True and "swapped" in state["shutoff_reason"]


@pytest.mark.asyncio
async def test_doses_with_no_effect_shut_off(setup):
    manager, link, user_id, profile = setup
    ph, _tds = in_range(profile)
    low = profile["tds_min"] - 100
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    for _ in range(4):
        await manager.evaluate(water(ph, low))
        await settle(manager)

    state = await db_manager.get_dosing_state()
    assert state["shutoff"] is True and "did not change" in state["shutoff_reason"]
    assert len(link.doses()) == 6          # 3 steps of Base A + Base B


@pytest.mark.asyncio
async def test_daily_limit_pauses_automatic_dosing(setup, monkeypatch):
    manager, link, user_id, profile = setup
    _ph, tds = in_range(profile)
    monkeypatch.setattr(settings, "dosing_ph_daily_max_ml", 1.5)
    await manager.set_automatic(ph=True, nutrients=False, user_id=user_id)

    high = profile["ph_max"] + 0.5
    await manager.evaluate(water(high, tds))
    await settle(manager)
    await manager.evaluate(water(high - 0.2, tds))      # still high, second dose would pass 1.5 mL

    assert len(link.doses()) == 1
    assert "24 h limit" in manager._status_text
    alerts = await db_manager.get_alerts(user_id)
    assert any("24 h limit" in a["message"] for a in alerts)


@pytest.mark.asyncio
async def test_rejected_dose_is_logged_and_not_judged(setup):
    manager, link, user_id, profile = setup
    _ph, tds = in_range(profile)
    link.reject = "over 24 h limit"
    await manager.set_automatic(ph=True, nutrients=False, user_id=user_id)

    await manager.evaluate(water(profile["ph_max"] + 0.5, tds))
    await settle(manager)

    recent = await db_manager.get_recent_doses()
    assert recent[0]["status"] == "rejected" and recent[0]["delivered_ml"] == 0
    assert manager._tracker.pending is None


@pytest.mark.asyncio
async def test_manual_dose_checks_limits_and_board(setup):
    manager, link, user_id, _profile = setup
    with pytest.raises(ValueError):
        await manager.manual_dose("ph_up", 50, user_id)
    link.online = False
    with pytest.raises(RuntimeError):
        await manager.manual_dose("ph_up", 1, user_id)
    link.online = True

    await manager.manual_dose("nutrients", 2, user_id)
    await settle(manager)
    assert link.doses() == [("nutrient_a", 2), ("nutrient_b", 2)]
    totals = await db_manager.get_daily_dose_totals()
    assert totals == {"nutrient_a": 2.0, "nutrient_b": 2.0}


@pytest.mark.asyncio
async def test_reset_clears_the_shutoff_and_re_enables_the_board(setup):
    manager, link, user_id, _profile = setup
    await manager._shutoff("test", user_id)
    await manager.reset_shutoff()

    state = await db_manager.get_dosing_state()
    assert state["shutoff"] is False and state["shutoff_reason"] is None
    assert link.sent[-1] == {"cmd": "enable", "on": True}


@pytest.mark.asyncio
async def test_automatic_needs_real_sensors(setup, monkeypatch):
    manager, _link, user_id, _profile = setup
    monkeypatch.setattr(settings, "use_mock_sensors", True)
    with pytest.raises(RuntimeError):
        await manager.set_automatic(ph=True, nutrients=False, user_id=user_id)


@pytest.mark.asyncio
async def test_state_reports_pumps_targets_and_history(setup):
    manager, _link, user_id, profile = setup
    await manager.manual_dose("ph_down", 1, user_id)
    await settle(manager)

    state = await manager.get_state(user_id)
    assert state["available"] and state["online"]
    assert [p["id"] for p in state["pumps"]] == ["ph_down", "ph_up", "nutrient_a", "nutrient_b"]
    assert state["pumps"][0]["daily_ml"] == 1.0
    assert state["targets"]["ph_min"] == profile["ph_min"]
    assert state["recent"][0]["pump"] == "ph_down"
    assert state["auto"]["ph_daily_max_ml"] == settings.dosing_ph_daily_max_ml
    assert state["auto"]["nutrient_daily_max_ml"] == settings.dosing_nutrient_daily_max_ml
    assert all("daily_max_ml" in p and "max_dose_ml" in p for p in state["pumps"])


async def log_pair(a_status="done", b_status="no_reply", ml=2.0):
    """Write a manual Base A / Base B pair to the dose log as if it had happened."""
    for pump, status in (("nutrient_a", a_status), ("nutrient_b", b_status)):
        dose_id = f"{pump}-{status}"
        await db_manager.log_dose({"dose_id": dose_id, "pump": pump,
                                   "requested_ml": ml, "source": "manual"})
        await db_manager.update_dose(dose_id, status, ml if status == "done" else None)


@pytest.mark.asyncio
async def test_base_b_rejected_by_the_board_is_topped_up_automatically(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    link.reject_pumps = {"nutrient_b"}
    await manager.manual_dose("nutrients", 2, user_id)
    await settle(manager)
    assert (await manager.get_state(user_id))["nutrient_imbalance"]["certain"] is True

    link.reject_pumps = set()
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)
    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses()[-1] == ("nutrient_b", 2)
    assert (await manager.get_state(user_id))["nutrient_imbalance"] is None


@pytest.mark.asyncio
async def test_unknown_base_b_pauses_nutrients_but_not_ph(setup):
    manager, link, user_id, profile = setup
    await log_pair(b_status="no_reply")
    await manager.set_automatic(ph=True, nutrients=True, user_id=user_id)

    await manager.evaluate(water(profile["ph_max"] + 0.5, profile["tds_min"] - 100))
    await settle(manager)

    assert link.doses() == [("ph_down", settings.dosing_ph_step_ml)]   # no nutrients
    alerts = await db_manager.get_alerts(user_id)
    assert any("Base B may not have been added" in a["message"] for a in alerts)
    shortfall = (await manager.get_state(user_id))["nutrient_imbalance"]
    assert shortfall == {"pump": "nutrient_b", "label": "Base B", "ml": 2.0,
                         "certain": False, "dose_ids": ["nutrient_b-no_reply"]}


@pytest.mark.asyncio
async def test_confirming_the_unknown_dose_resumes_nutrients(setup):
    manager, link, user_id, profile = setup
    ph, _tds = in_range(profile)
    await log_pair(b_status="no_reply")
    await manager.confirm_nutrient_added()

    assert (await manager.get_state(user_id))["nutrient_imbalance"] is None
    totals = await db_manager.get_daily_dose_totals()
    assert totals["nutrient_b"] == 2.0

    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)
    await manager.evaluate(water(ph, profile["tds_min"] - 100))
    await settle(manager)
    step = settings.dosing_nutrient_step_ml
    assert link.doses() == [("nutrient_a", step), ("nutrient_b", step)]


@pytest.mark.asyncio
async def test_confirm_needs_an_unconfirmed_base_b(setup):
    manager, _link, _user_id, _profile = setup
    with pytest.raises(RuntimeError):
        await manager.confirm_nutrient_added()


async def log_pair_with_board(b_status="no_reply", ml=2.0, before=5.0, uptime=100):
    """A pair whose Base B result never arrived, with the board's totals at send time."""
    await db_manager.log_dose({"dose_id": "a1", "pump": "nutrient_a",
                               "requested_ml": ml, "source": "auto"})
    await db_manager.update_dose("a1", "done", ml)
    await db_manager.log_dose({"dose_id": "b1", "pump": "nutrient_b", "requested_ml": ml,
                               "source": "auto", "board_ml_before": before,
                               "board_uptime_before": uptime})
    await db_manager.update_dose("b1", b_status)


def board_status(link, b_daily_ml, uptime=400, pumping="none"):
    link.status = {"enabled": True, "pumping": pumping, "uptime_s": uptime,
                   "pumps": {"nutrient_b": {"daily_ml": b_daily_ml}}}


@pytest.mark.asyncio
async def test_board_total_shows_base_b_went_in(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_pair_with_board()
    board_status(link, 7.0)              # 5.0 before + the 2 mL dose
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == []            # nothing to top up
    assert (await manager.get_state(user_id))["nutrient_imbalance"] is None
    alerts = await db_manager.get_alerts(user_id)
    assert not any("Base B may not have been added" in a["message"] for a in alerts)
    row = next(r for r in await db_manager.get_recent_doses() if r["dose_id"] == "b1")
    assert row["status"] == "done" and row["delivered_ml"] == 2.0


@pytest.mark.asyncio
async def test_board_total_shows_base_b_never_went_in(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_pair_with_board()
    board_status(link, 5.0)              # unchanged: the pump never ran
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == [("nutrient_b", 2.0)]
    assert (await manager.get_state(user_id))["nutrient_imbalance"] is None


@pytest.mark.asyncio
async def test_board_total_tops_up_a_partial_base_b(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_pair_with_board()
    board_status(link, 5.5)              # only 0.5 of 2 mL went in
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == [("nutrient_b", 1.5)]


@pytest.mark.asyncio
@pytest.mark.parametrize("b_daily_ml, uptime, pumping", [
    (1.0, 400, "none"),          # 24 h total reset since the dose
    (9.5, 400, "none"),          # rose by more than the dose
    (7.0, 100, "none"),          # status still from when the dose was sent
    (7.0, 400, "nutrient_b"),    # pump still running
])
async def test_board_total_that_cant_be_compared_still_asks(setup, b_daily_ml, uptime, pumping):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_pair_with_board()
    board_status(link, b_daily_ml, uptime=uptime, pumping=pumping)
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == []
    shortfall = (await manager.get_state(user_id))["nutrient_imbalance"]
    assert shortfall == {"pump": "nutrient_b", "label": "Base B", "ml": 2.0,
                         "certain": False, "dose_ids": ["b1"]}


@pytest.mark.asyncio
async def test_doses_record_the_board_total_when_sent(setup):
    manager, link, user_id, _profile = setup
    link.status = {"enabled": True, "pumping": "none", "uptime_s": 250,
                   "pumps": {"nutrient_a": {"daily_ml": 3.0}, "nutrient_b": {"daily_ml": 4.0}}}
    await manager.manual_dose("nutrients", 2, user_id)
    await settle(manager)

    rows = {r["pump"]: r for r in await db_manager.get_recent_doses()}
    assert rows["nutrient_a"]["board_ml_before"] == 3.0
    assert rows["nutrient_b"]["board_ml_before"] == 4.0
    assert rows["nutrient_b"]["board_uptime_before"] == 250


async def log_doses(*doses):
    """Write finished doses: (dose_id, pump, ml)."""
    for dose_id, pump, ml in doses:
        await db_manager.log_dose({"dose_id": dose_id, "pump": pump,
                                   "requested_ml": ml, "source": "manual"})
        await db_manager.update_dose(dose_id, "done", ml)


@pytest.mark.asyncio
async def test_extra_base_b_is_evened_out_with_base_a(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_doses(("a1", "nutrient_a", 2.0), ("b1", "nutrient_b", 2.0), ("b2", "nutrient_b", 2.0))
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == [("nutrient_a", 2.0)]          # Base A only, no Base B
    assert (await manager.get_state(user_id))["nutrient_imbalance"] is None


@pytest.mark.asyncio
async def test_balance_now_adds_exactly_the_gap_once(setup):
    manager, link, user_id, _profile = setup
    await log_doses(("a1", "nutrient_a", 2.0), ("b1", "nutrient_b", 2.0), ("b2", "nutrient_b", 2.0))

    await manager.balance_now(user_id)
    await settle(manager)
    assert link.doses() == [("nutrient_a", 2.0)]

    with pytest.raises(RuntimeError, match="already even"):
        await manager.balance_now(user_id)                 # a second click adds nothing
    assert link.doses() == [("nutrient_a", 2.0)]


@pytest.mark.asyncio
async def test_balance_now_refuses_while_a_dose_is_running(setup):
    manager, link, user_id, _profile = setup
    await log_doses(("a1", "nutrient_a", 2.0))
    link.hold = True                     # the board never answers, so the dose stays running
    await manager.balance_now(user_id)
    with pytest.raises(RuntimeError, match="already running"):
        await manager.balance_now(user_id)
    for _ in range(200):                 # let the held dose reach the board
        if link.doses():
            break
        await asyncio.sleep(0.01)
    assert link.doses() == [("nutrient_b", 2.0)]
    await manager.stop_now()


@pytest.mark.asyncio
async def test_state_lists_every_dose_from_the_last_24_hours(setup):
    manager, _link, user_id, _profile = setup
    for i in range(12):
        await db_manager.log_dose({"dose_id": f"d{i}", "pump": "ph_down",
                                   "requested_ml": 1.0, "source": "manual"})
    async with aiosqlite.connect(db_manager.db_path) as db:   # one dose from 2 days ago
        await db.execute("UPDATE dose_log SET created_at = datetime('now', '-2 day') "
                         "WHERE dose_id = 'd0'")
        await db.commit()

    recent = (await manager.get_state(user_id))["recent"]
    assert [d["dose_id"] for d in recent] == [f"d{i}" for i in range(11, 0, -1)]


async def age_doses(hours_by_id):
    """Move doses back in time: {dose_id: hours ago}."""
    async with aiosqlite.connect(db_manager.db_path) as db:
        for dose_id, hours in hours_by_id.items():
            await db.execute("UPDATE dose_log SET created_at = datetime('now', ?) WHERE dose_id = ?",
                             (f"-{hours} hours", dose_id))
        await db.commit()


@pytest.mark.asyncio
async def test_extra_base_b_counts_against_a_base_a_older_than_a_day(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_doses(("a1", "nutrient_a", 2.0))
    await db_manager.log_dose({"dose_id": "b1", "pump": "nutrient_b",
                               "requested_ml": 2.0, "source": "auto"})
    await db_manager.update_dose("b1", "no_reply")
    await log_doses(("b2", "nutrient_b", 2.0), ("b3", "nutrient_b", 2.0))
    await age_doses({"a1": 30, "b1": 30})
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == [("nutrient_a", 2.0)]


@pytest.mark.asyncio
async def test_pair_split_by_the_24_hour_edge_stays_even(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_doses(("a1", "nutrient_a", 2.0), ("b1", "nutrient_b", 2.0))
    await age_doses({"a1": 24.5, "b1": 23.5})
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == []
    assert (await manager.get_state(user_id))["nutrient_imbalance"] is None


@pytest.mark.asyncio
async def test_unevenness_older_than_the_window_is_left_alone(setup):
    manager, link, user_id, profile = setup
    ph, tds = in_range(profile)
    await log_doses(("b0", "nutrient_b", 2.0),
                    ("a1", "nutrient_a", 2.0), ("b1", "nutrient_b", 2.0))
    await age_doses({"b0": 48})            # window starts with Base A, so b0 isn't counted
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    assert link.doses() == []



@pytest.mark.asyncio
async def test_a_working_dose_is_remembered(setup):
    manager, link, user_id, profile = setup
    ph, _tds = in_range(profile)
    low = profile["tds_min"] - 100
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, low))
    await settle(manager)
    await manager.evaluate(water(ph, low + 40))      # the dose raised TDS by 40 ppm

    rows = await db_manager.get_dose_responses("nutrients")
    assert [(r["ml"], r["before"], r["after"]) for r in rows] == [
        (settings.dosing_nutrient_step_ml, low, low + 40)]


@pytest.mark.asyncio
async def test_learned_effect_sizes_a_big_gap_larger(setup):
    manager, link, user_id, profile = setup
    ph, _tds = in_range(profile)
    for _ in range(3):                                # 2 mL raised TDS 20 ppm each time
        await db_manager.add_dose_response("nutrients", 2.0, 400, 420)
    middle = (profile["tds_min"] + profile["tds_max"]) / 2
    tds = middle - 100                               # half of 100 ppm at 10 ppm/mL = 5 mL
    tds = min(tds, profile["tds_min"] - 1)
    await manager.set_automatic(ph=False, nutrients=True, user_id=user_id)

    await manager.evaluate(water(ph, tds))
    await settle(manager)

    expected = round(min(max(0.5 * (middle - tds) / 10.0, settings.dosing_nutrient_step_ml / 2),
                         settings.dosing_nutrient_max_step_ml), 1)
    assert link.doses() == [("nutrient_a", expected), ("nutrient_b", expected)]
    assert expected > settings.dosing_nutrient_step_ml
