"""Tests for the hardware-independent dosing rules and fail-safes."""

import pytest

from backend.src.services.dosing_controller import (
    NO_EFFECT_LIMIT,
    ResponseTracker,
    Streaks,
    Targets,
    choose_action,
    dose_size,
    effect_per_ml,
    judge_response,
    nutrient_imbalance,
    read_water,
)

TARGETS = Targets(ph_min=5.5, ph_max=6.5, tds_min=600, tds_max=900)


def reading(ph=6.0, tds=700):
    return {
        "ph": {"status": "ok", "ph": ph},
        "ec": {"status": "ok", "tds_ppm": tds},
    }


def decide(ph, tds, *, want_ph=True, want_nutrients=True, confirm=1):
    water = read_water(reading(ph, tds))
    streaks = Streaks()
    for _ in range(confirm):
        streaks.update(water, TARGETS)
    return choose_action(water, TARGETS, streaks, want_ph=want_ph,
                         want_nutrients=want_nutrients, confirm=confirm)


def test_in_range_does_nothing():
    action, why = decide(6.0, 700)
    assert action is None
    assert "in range" in why


def test_high_ph_doses_ph_down_and_low_ph_doses_ph_up():
    assert decide(6.9, 700)[0] == "ph_down"
    assert decide(5.0, 700)[0] == "ph_up"


def test_low_tds_doses_nutrients_before_fixing_ph():
    assert decide(6.9, 400)[0] == "nutrients"


def test_each_loop_only_acts_when_turned_on():
    assert decide(6.9, 400, want_nutrients=False)[0] == "ph_down"
    assert decide(6.0, 400, want_nutrients=False)[0] is None
    assert decide(6.9, 700, want_ph=False)[0] is None


def test_needs_several_readings_in_a_row_before_acting():
    water = read_water(reading(6.9, 700))
    streaks = Streaks()
    for count in range(1, 3):
        streaks.update(water, TARGETS)
        action, why = choose_action(water, TARGETS, streaks, want_ph=True,
                                    want_nutrients=True, confirm=3)
        assert action is None and f"({count}/3)" in why
    streaks.update(water, TARGETS)
    assert choose_action(water, TARGETS, streaks, want_ph=True,
                         want_nutrients=True, confirm=3)[0] == "ph_down"


def test_an_in_range_reading_restarts_the_count():
    streaks = Streaks()
    streaks.update(read_water(reading(6.9)), TARGETS)
    streaks.update(read_water(reading(6.0)), TARGETS)
    assert streaks.ph_high == 0


@pytest.mark.parametrize("ph", [2.5, 11.0, float("nan")])
def test_impossible_ph_is_a_fault(ph):
    water = read_water(reading(ph=ph))
    assert water.fault and "pH sensor" in water.fault


def test_impossible_tds_is_a_fault():
    assert "TDS sensor" in read_water(reading(tds=1500)).fault


def test_missing_readings_are_skipped_not_faults():
    water = read_water({"ph": {"status": "error"}, "ec": {"status": "ok", "tds_ppm": 1.0}})
    assert water.fault is None
    assert water.ph is None and water.tds is None
    assert "probe in the water" in water.note


@pytest.mark.parametrize("action,before,after,verdict", [
    ("ph_down", 7.0, 6.6, "ok"),
    ("ph_down", 7.0, 6.98, "no_effect"),
    ("ph_down", 7.0, 7.3, "wrong_way"),
    ("ph_up", 5.0, 5.4, "ok"),
    ("ph_up", 5.0, 4.7, "wrong_way"),
    ("nutrients", 500, 560, "ok"),
    ("nutrients", 500, 502, "no_effect"),
])
def test_judge_response(action, before, after, verdict):
    assert judge_response(action, before, after) == verdict


def test_wrong_way_response_shuts_off():
    tracker = ResponseTracker()
    tracker.record("ph_down", 7.0, now=0)
    reason = tracker.check(read_water(reading(ph=7.4)))
    assert reason and "swapped" in reason


def test_repeated_no_effect_shuts_off():
    tracker = ResponseTracker()
    reason = None
    for i in range(NO_EFFECT_LIMIT):
        tracker.record("nutrients", 500, now=i)
        reason = tracker.check(read_water(reading(tds=501)))
    assert reason and "did not change" in reason


def test_an_effective_dose_clears_the_no_effect_count():
    tracker = ResponseTracker()
    tracker.record("ph_up", 5.0, now=0)
    tracker.check(read_water(reading(ph=5.0)))
    tracker.record("ph_up", 5.0, now=1)
    tracker.check(read_water(reading(ph=5.3)))
    assert tracker.no_effect["ph"] == 0


def test_opposite_ph_correction_within_an_hour_is_overshoot():
    tracker = ResponseTracker()
    tracker.record("ph_down", 7.0, now=0)
    assert tracker.overshoot("ph_up", now=30 * 60)
    assert tracker.overshoot("ph_down", now=30 * 60) is None
    assert tracker.overshoot("ph_up", now=2 * 60 * 60) is None


def test_profile_with_inverted_range_is_rejected():
    with pytest.raises(ValueError):
        Targets.from_profile({"ph_min": 7, "ph_max": 6, "tds_min": 1, "tds_max": 2})


def dose(id, pump, status, ml=2.0, delivered=None):
    return {"id": id, "dose_id": f"d{id}", "pump": pump, "status": status,
            "requested_ml": ml, "delivered_ml": delivered}


def gap(pump, ml, certain=True, ids=()):
    label = {"nutrient_a": "Base A", "nutrient_b": "Base B"}[pump]
    return {"pump": pump, "label": label, "ml": ml, "certain": certain, "dose_ids": list(ids)}


def test_matched_pair_is_even():
    rows = [dose(2, "nutrient_b", "done", delivered=2), dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows) is None


def test_rejected_base_b_leaves_base_b_behind():
    rows = [dose(2, "nutrient_b", "rejected", delivered=0), dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows) == gap("nutrient_b", 2.0)


def test_partly_stopped_base_b_counts_what_went_in():
    rows = [dose(2, "nutrient_b", "stopped", delivered=1.4), dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows)["ml"] == 0.6


def test_base_b_with_no_reply_is_uncertain():
    rows = [dose(2, "nutrient_b", "no_reply"), dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows) == gap("nutrient_b", 2.0, certain=False, ids=["d2"])


def test_a_top_up_after_the_pair_evens_it_out():
    rows = [dose(3, "nutrient_b", "done", delivered=2), dose(2, "nutrient_b", "rejected", delivered=0),
            dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows) is None


def test_failed_base_a_needs_no_matching():
    assert nutrient_imbalance([dose(1, "nutrient_a", "rejected", delivered=0)]) is None


def test_extra_base_b_leaves_base_a_behind():
    rows = [dose(3, "nutrient_b", "done", delivered=2), dose(2, "nutrient_b", "done", delivered=2),
            dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows) == gap("nutrient_a", 2.0)


def test_unknown_dose_on_the_side_ahead_still_allows_filling_the_gap():
    # Base A is behind by at least 2 mL whether or not the unknown Base B went in
    rows = [dose(4, "nutrient_b", "no_reply"), dose(3, "nutrient_b", "done", delivered=2),
            dose(2, "nutrient_b", "done", delivered=2), dose(1, "nutrient_a", "done", delivered=2)]
    assert nutrient_imbalance(rows) == gap("nutrient_a", 2.0)


def test_base_b_whose_base_a_left_the_window_is_ignored():
    rows = [dose(3, "nutrient_b", "done", delivered=2), dose(2, "nutrient_a", "done", delivered=2),
            dose(1, "nutrient_b", "done", delivered=2)]
    assert nutrient_imbalance(rows) is None


def response(ml, before, after):
    return {"ml": ml, "before": before, "after": after}


def test_effect_per_ml_needs_two_samples():
    assert effect_per_ml([]) is None
    assert effect_per_ml([response(2, 500, 540)]) is None


def test_effect_per_ml_is_the_median():
    samples = [response(2, 500, 540), response(2, 500, 560), response(2, 500, 900)]
    assert effect_per_ml(samples) == 30.0          # 20, 30, 200 ppm per mL -> 30


def test_dose_size_uses_the_fixed_step_until_it_has_learned():
    assert dose_size("nutrients", read_water(reading(tds=300)), TARGETS, None,
                     step=2, fraction=0.5, largest=6) == 2


def test_dose_size_closes_part_of_a_big_gap_up_to_the_largest():
    # middle of 600-900 is 750; 450 ppm short; half of it at 20 ppm/mL = 11.25 -> capped at 6
    assert dose_size("nutrients", read_water(reading(tds=300)), TARGETS, 20.0,
                     step=2, fraction=0.5, largest=6) == 6


def test_dose_size_gets_smaller_near_the_target():
    # 150 ppm short of 750: half at 30 ppm/mL = 2.5 mL
    assert dose_size("nutrients", read_water(reading(tds=600)), TARGETS, 30.0,
                     step=2, fraction=0.5, largest=6) == 2.5
    # 40 ppm short: 0.7 mL, raised to half a step
    assert dose_size("nutrients", read_water(reading(tds=710)), TARGETS, 30.0,
                     step=2, fraction=0.5, largest=6) == 1.0


def test_dose_size_for_ph_aims_at_the_middle():
    # pH 7.0 vs middle 6.0; half of 1.0 at 0.25 pH per mL = 2 mL
    assert dose_size("ph_down", read_water(reading(ph=7.0)), TARGETS, 0.25,
                     step=1, fraction=0.5, largest=3) == 2.0


def test_tracker_keeps_what_a_working_dose_did():
    tracker = ResponseTracker()
    tracker.record("nutrients", 500, now=0, ml=2)
    tracker.check(read_water(reading(tds=540)))
    assert tracker.learned == ("nutrients", 2, 500, 540)
    tracker.record("nutrients", 540, now=1, ml=2)
    tracker.check(read_water(reading(tds=541)))     # no effect: nothing learned
    assert tracker.learned == ("nutrients", 2, 500, 540)
