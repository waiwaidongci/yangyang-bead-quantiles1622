"""反复过筛换算范围的领域用例：锚点合并、区间换算、跨档与算不出。"""

import pytest

from src.domain.fixtures import range_late_rows, range_rows
from src.domain.ranges import (
    SieveSegment,
    anchors_for,
    evaluate,
    grade,
    parse_range_rows,
)
from src.domain.spec import TEST, REFERENCE


def _seg(pass_id, lower, upper, count, bench=TEST, source="original"):
    return SieveSegment(bench, "CAL-X", pass_id, lower, upper, count, source)


def _study(rows=None):
    return parse_range_rows(rows or range_rows())


def test_overlapping_passes_must_agree_on_cumulative_counts():
    segments = [_seg("P1", 80, 120, 30), _seg("P1", 120, 160, 70),
                _seg("P2", 80, 140, 60), _seg("P2", 140, 160, 99)]
    with pytest.raises(ValueError) as error:
        anchors_for(TEST, segments)
    assert "累计报数" in str(error.value)


def test_consistent_passes_merge_into_anchors():
    segments = [_seg("P1", 80, 120, 30), _seg("P1", 120, 160, 70),
                _seg("P2", 80, 140, 60), _seg("P2", 140, 160, 40)]
    anchors = anchors_for(TEST, segments)
    assert anchors.total == 100
    assert anchors.edges == (80.0, 120.0, 140.0, 160.0)
    assert anchors.cumulative == (0, 30, 60, 100)
    assert anchors.support_um == (80.0, 160.0)


def test_reading_between_anchors_gets_a_percentile_band():
    anchors = anchors_for(TEST, [_seg("P1", 80, 120, 30), _seg("P1", 120, 140, 40),
                                 _seg("P1", 140, 160, 30)])
    low, high = anchors.percentile_bounds(130)
    assert low == pytest.approx(0.3)
    assert high == pytest.approx(0.7)
    exact = anchors.percentile_bounds(140)
    assert exact == (pytest.approx(0.7), pytest.approx(0.7))


def test_reading_outside_support_is_uncomputable():
    study = _study()
    result = evaluate(study, [])
    by_id = {item["sample_id"]: item for item in result["items"]}
    assert by_id["GB-1129-09"]["status"] == "resieve_pending"
    assert by_id["GB-1129-09"]["reason"] == "uncomputable"
    assert by_id["GB-1129-09"]["low_um"] is None


def test_demo_initial_ranges_and_reasons():
    result = evaluate(_study(), [])
    by_id = {item["sample_id"]: item for item in result["items"]}
    assert by_id["GB-1129-01"]["grade"] == "fine"
    assert by_id["GB-1129-01"]["basis"] == "conversion"
    assert by_id["GB-1129-03"]["reason"] == "cross_grade"
    assert by_id["GB-1129-03"]["status"] == "resieve_pending"
    assert by_id["GB-1129-10"]["reason"] == "cross_grade"
    assert by_id["RF-1129-11"]["bench"] == "reference"
    assert by_id["RF-1129-11"]["status"] == "resieve_pending"
    assert by_id["RF-1129-11"]["reason"] == "cross_grade"
    pending = [order["sample_id"] for order in result["orders"]
               if order["status"] == "pending"]
    assert pending == ["GB-1129-03", "GB-1129-04", "GB-1129-05", "GB-1129-06",
                       "GB-1129-09", "GB-1129-10", "RF-1129-11"]


def test_range_never_widens_as_anchors_are_added():
    study = _study()
    before = evaluate(study, [])
    late = range_late_rows()
    cells = {
        TEST: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
               for row in late if row["bench"] == TEST],
        REFERENCE: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                     "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
                    for row in late if row["bench"] == REFERENCE],
    }
    after = evaluate(study, [{"seq": 1, "type": "late", **cells}])
    before_items = {item["sample_id"]: item for item in before["items"]}
    for item in after["items"]:
        old = before_items[item["sample_id"]]
        if old["low_um"] is None or item["low_um"] is None:
            continue
        assert item["low_um"] >= old["low_um"]
        assert item["high_um"] <= old["high_um"]


def test_grade_boundaries_are_right_closed():
    assert grade(149.999, 150.0, 212.0) == "fine"
    assert grade(150.0, 150.0, 212.0) == "medium"
    assert grade(212.0, 150.0, 212.0) == "coarse"


def test_late_narrows_pending_order_and_withdraws_it():
    study = _study()
    late = range_late_rows()
    cells = {
        TEST: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
               for row in late if row["bench"] == TEST],
        REFERENCE: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                     "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
                    for row in late if row["bench"] == REFERENCE],
    }
    result = evaluate(study, [{"seq": 1, "type": "late", **cells}])
    by_id = {item["sample_id"]: item for item in result["items"]}
    assert by_id["GB-1129-04"]["status"] == "graded"
    assert by_id["GB-1129-04"]["order"]["status"] == "withdrawn"
    assert by_id["GB-1129-04"]["basis"] == "conversion"
    # 补筛只收窄，05 仍然跨档，复筛单保留。
    assert by_id["GB-1129-05"]["status"] == "resieve_pending"
    assert by_id["GB-1129-05"]["order"]["status"] == "pending"


def test_accepted_order_waits_for_measurement_despite_late_sieve():
    study = _study()
    late = range_late_rows()
    cells = {
        TEST: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
               for row in late if row["bench"] == TEST],
        REFERENCE: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                     "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
                    for row in late if row["bench"] == REFERENCE],
    }
    events = [{"seq": 1, "type": "accept", "sample_id": "GB-1129-05"},
              {"seq": 2, "type": "late", **cells}]
    result = evaluate(study, events)
    by_id = {item["sample_id"]: item for item in result["items"]}
    assert by_id["GB-1129-05"]["status"] == "awaiting_measurement"
    assert by_id["GB-1129-05"]["order"]["status"] == "accepted"
    assert by_id["GB-1129-05"]["grade"] is None


def test_late_before_accept_can_leave_nothing_to_accept():
    study = _study()
    late = range_late_rows()
    cells = {
        TEST: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
               for row in late if row["bench"] == TEST],
        REFERENCE: [{"pass_id": row["pass_id"], "lower_um": row["lower_um"],
                     "upper_um": row["upper_um"], "bead_count": row["bead_count"]}
                    for row in late if row["bench"] == REFERENCE],
    }
    with pytest.raises(ValueError):
        evaluate(study, [{"seq": 1, "type": "late", **cells},
                         {"seq": 2, "type": "accept", "sample_id": "GB-1129-04"}])


def test_measurement_sets_final_grade_and_basis():
    study = _study()
    events = [{"seq": 1, "type": "accept", "sample_id": "GB-1129-03"},
              {"seq": 2, "type": "measure", "sample_id": "GB-1129-03", "d50_um": 155}]
    result = evaluate(study, events)
    item = {entry["sample_id"]: entry for entry in result["items"]}["GB-1129-03"]
    assert item["status"] == "graded"
    assert item["grade"] == "medium"
    assert item["basis"] == "measured"
    assert "155" in item["basis_detail"]


def test_measurement_requires_acceptance():
    study = _study()
    with pytest.raises(ValueError):
        evaluate(study, [{"seq": 1, "type": "measure", "sample_id": "GB-1129-03",
                          "d50_um": 155}])


def test_pass_starting_above_zero_cannot_skip_fines():
    segments = [_seg("P1", 80, 120, 40), _seg("P1", 120, 160, 60), _seg("P2", 120, 160, 40)]
    with pytest.raises(ValueError) as error:
        anchors_for(TEST, segments)
    assert "漏记" in str(error.value)


def test_parse_rejects_conflicting_dual_bench_raw_readings():
    rows = [dict(row) for row in range_rows()]
    extra = dict(rows[-1])
    extra.update({"bench": REFERENCE, "sample_id": "GB-1129-01", "source": "original"})
    rows.append(extra)
    with pytest.raises(ValueError) as error:
        parse_range_rows(rows)
    assert "参考台读数" in str(error.value)


def test_parse_rejects_reports_from_different_batches():
    rows = [dict(row) for row in range_rows()]
    rows[0]["batch"] = "CAL-OTHER"
    with pytest.raises(ValueError) as error:
        parse_range_rows(rows)
    assert "同一校准批" in str(error.value)


def test_parse_rejects_reading_with_sieve_fields():
    rows = [dict(row) for row in range_rows()]
    rows[0]["sample_id"] = "GB-X"
    with pytest.raises(ValueError) as error:
        parse_range_rows(rows)
    assert "过筛记录" in str(error.value)
