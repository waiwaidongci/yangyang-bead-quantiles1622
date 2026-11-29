"""Seed data for the simulated 澄砂磨料 glass-bead QA team."""

from .spec import (
    BASELINE,
    BLIND,
    COLUMNS,
    LATE,
    ORIGINAL,
    RANGE_COLUMNS,
    READING,
    REFERENCE,
    SIEVE,
    TEST,
    TRANSFER,
)


def demo_rows() -> list[dict[str, str]]:
    # Both benches archive separate count histograms from comparable calibration
    # populations. The same percentile spans different widths on the two sieves.
    test_counts = (12, 38, 90, 120, 120, 100, 55, 15)
    reference_counts = (10, 42, 95, 117, 125, 105, 53, 19)
    test_edges = (80, 98, 118, 136, 156, 174, 191, 215, 243)
    reference_edges = (90, 110, 130, 150, 175, 195, 212, 235, 260)
    rows = []
    for bench, lot, edges, counts in (
        (TEST, "BASE-S11", test_edges, test_counts),
        (REFERENCE, "BASE-S07", reference_edges, reference_counts),
    ):
        for lower, upper, count in zip(edges[:-1], edges[1:], counts, strict=True):
            rows.append(_entry(BASELINE, bench, lot, lower=lower, upper=upper, count=count))

    # Coded production aliquots from a later shift. Lab references are recorded
    # independently and opened only after the baseline transformation is fixed.
    for code, test, reference in (
        ("01", 108, 119), ("02", 126, 140), ("03", 141, 157),
        ("04", 150, 168), ("05", 161, 180), ("06", 175, 197),
        ("07", 183, 205), ("08", 196, 217), ("09", 205, 224),
        ("10", 224, 244), ("11", 74, 86), ("12", 236, 253),
    ):
        sample = f"BLD-{code}"
        rows.append(_entry(BLIND, TEST, sample, diameter=test))
        rows.append(_entry(BLIND, REFERENCE, sample, diameter=reference))

    for suffix, diameter in (
        ("01", 122), ("02", 151), ("03", 201), ("04", 191),
        ("05", 75), ("06", 249), ("07", 239),
    ):
        rows.append(_entry(TRANSFER, TEST, f"GB-1129-{suffix}", diameter=diameter))
    return rows


def _entry(stage: str, bench: str, sample: str, *, lower: int | str = "", upper: int | str = "",
           count: int | str = "", diameter: int | str = "") -> dict[str, str]:
    return dict(zip(COLUMNS, map(str, (stage, bench, sample, lower, upper, count, diameter)), strict=True))


# ---------------------------------------------------------------------------
# 反复过筛换算范围：同一校准批在两台各自用几套筛网过筛。
# ---------------------------------------------------------------------------

# 两台记录同一堆珠的两套底层累计分布（与 demo_rows 的校准批一致），过筛段按各自
# 筛网切分；重叠筛孔上两套筛网的累计报数必须吻合。
_RANGE_TEST_CDF = ((80, 98, 118, 136, 156, 174, 191, 215, 243),
                   (12, 38, 90, 120, 120, 100, 55, 15))
_RANGE_REFERENCE_CDF = ((90, 110, 130, 150, 175, 195, 212, 235, 260),
                        (10, 42, 95, 117, 125, 105, 53, 19))
_RANGE_BEADS = 10_000

# 主筛网与补筛网各一套，补筛网在窄段上加密、覆盖同一边界。
_RANGE_TEST_SCREENS = {
    "T-A": (80, 118, 156, 191, 243),
    "T-B": (80, 100, 136, 174, 215, 243),
}
_RANGE_REFERENCE_SCREENS = {
    "R-A": (90, 130, 175, 212, 260),
    "R-B": (90, 110, 150, 195, 235, 260),
}
# 晚到的补筛记录：只追加在已有筛孔之间的窄段上，不改变已登记边界上的累计数。
_RANGE_TEST_LATE = (80, 110, 145, 165, 185, 200, 220, 243)
_RANGE_REFERENCE_LATE = (90, 105, 140, 155, 165, 188, 205, 225, 245, 260)

# 待分档批：两台各自的报数。初始范围里待校准台 03、04、05、06、10 跨档，09 超出
# 支持区间；参考台 RF-1129-11 的自身报数恰在锚点 140 上，初始允许范围跨档，补筛
# 登记 140 锚点后收窄为单档。
_RANGE_READINGS = (
    ("GB-1129-01", 90, None),
    ("GB-1129-02", 108, None),
    ("GB-1129-03", 141, None),
    ("GB-1129-04", 151, None),
    ("GB-1129-05", 175, None),
    ("GB-1129-06", 201, None),
    ("GB-1129-07", 215, None),
    ("GB-1129-08", 239, None),
    ("GB-1129-09", 75, None),
    ("GB-1129-10", 160, None),
    ("RF-1129-11", None, 140),
)


def _cumulative(edges: tuple[int, ...], counts: tuple[int, ...], at: int) -> int:
    total = sum(counts)
    if at <= edges[0]:
        return 0
    if at >= edges[-1]:
        return total
    before = 0
    for lower, upper, count in zip(edges[:-1], edges[1:], counts, strict=True):
        if at == lower:
            return before
        if at < upper:
            fraction = (at - lower) / (upper - lower)
            return before + fraction * count
        before += count
    return total


def _screen_cumulative(edges: tuple[int, ...], cdf: tuple[tuple[int, ...], tuple[int, ...]]) -> list[int]:
    truth_edges, truth_counts = cdf
    total = sum(truth_counts)
    values = []
    for edge in edges:
        exact = _cumulative(truth_edges, truth_counts, edge)
        values.append(round(exact / total * _RANGE_BEADS))
    values[0] = 0
    values[-1] = _RANGE_BEADS
    return values


def _sieve_rows(bench: str, pass_id: str, edges: tuple[int, ...],
                cdf: tuple[tuple[int, ...], tuple[int, ...]], *, source: str = ORIGINAL,
                batch: str) -> list[dict[str, str]]:
    values = _screen_cumulative(edges, cdf)
    rows = []
    for (lower, upper), before, after in zip(zip(edges[:-1], edges[1:], strict=True),
                                              values[:-1], values[1:], strict=True):
        rows.append(_range_entry(SIEVE, bench, batch, pass_id, lower=lower, upper=upper,
                                 count=after - before, source=source))
    return rows


def range_rows() -> list[dict[str, str]]:
    """反复过筛演示台账：两台各两套主筛网与各自的报数。

    所有过筛记录同属校准批 ``CAL-1129``，重叠筛孔上的累计报数由同一套底层累计
    分布生成，因此各套筛网互相吻合。晚到补筛段另由 :func:`range_late_rows` 提供，
    通过补录接口追加，用来演示补筛收窄范围后的撤单与定档。
    """
    batch = "CAL-1129"
    rows = []
    for pass_id, edges in _RANGE_TEST_SCREENS.items():
        rows.extend(_sieve_rows(TEST, pass_id, edges, _RANGE_TEST_CDF, batch=batch))
    for pass_id, edges in _RANGE_REFERENCE_SCREENS.items():
        rows.extend(_sieve_rows(REFERENCE, pass_id, edges, _RANGE_REFERENCE_CDF, batch=batch))
    for sample, test_reading, reference_reading in _RANGE_READINGS:
        if test_reading is not None:
            rows.append(_range_entry(READING, TEST, batch, "", sample=sample,
                                     diameter=test_reading))
        if reference_reading is not None:
            # 参考台自己的报数也是反复过筛的一次报数，标 original。
            rows.append(_range_entry(READING, REFERENCE, batch, "", sample=sample,
                                     diameter=reference_reading))
    return rows


def range_late_rows() -> list[dict[str, str]]:
    """晚到补筛记录：只给出窄段，导入运行后按补录事件追加。"""
    batch = "CAL-1129"
    rows = _sieve_rows(TEST, "T-LATE", _RANGE_TEST_LATE, _RANGE_TEST_CDF,
                       source=LATE, batch=batch)
    rows.extend(_sieve_rows(REFERENCE, "R-LATE", _RANGE_REFERENCE_LATE, _RANGE_REFERENCE_CDF,
                            source=LATE, batch=batch))
    return rows


def _range_entry(stage: str, bench: str, batch: str, pass_id: str, *, sample: str = "",
                 lower: int | str = "", upper: int | str = "", count: int | str = "",
                 diameter: int | str = "", source: str = ORIGINAL) -> dict[str, str]:
    return dict(zip(RANGE_COLUMNS,
                    map(str, (stage, bench, batch, pass_id, sample, lower, upper, count,
                              diameter, source)), strict=True))
