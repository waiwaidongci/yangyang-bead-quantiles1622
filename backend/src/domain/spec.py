"""CSV fields, reference grades, and analysis options for the two sieve benches."""

PROJECT = {
    "id": "yangyang-bead-quantiles",
    "title": "蚀刻磨料玻璃珠筛网跨台分档",
    "direction": "分位数对齐变换",
    "method": "经验分位数映射与盲样配对评估",
    "entities": "校准直方图、盲样台账、跨台分档单",
    "dataset_name": "yangyang-bead-quantiles-demo",
}
COLUMNS = ("stage", "bench", "sample_id", "lower_um", "upper_um", "bead_count", "d50_um")
BASELINE, BLIND, TRANSFER = "baseline", "blind", "transfer"
TEST, REFERENCE = "test", "reference"
FINE, MEDIUM, COARSE = "fine", "medium", "coarse"
MAX_DIAMETER_UM = 10_000.0

PARAMETERS = {
    "fine_cut_um": {"label": "参考台细档上界（μm）", "type": "number", "default": 150.0,
                    "min": 0.1, "max": MAX_DIAMETER_UM},
    "coarse_cut_um": {"label": "参考台粗档起点（μm）", "type": "number", "default": 212.0,
                      "min": 0.1, "max": MAX_DIAMETER_UM},
    "tail_fraction": {"label": "每端低覆盖复核比例（0 关闭）", "type": "number", "default": 0.02,
                      "min": 0.0, "max": 0.25},
    "ambiguity_um": {"label": "参考档界两侧复核带（μm，0 关闭）", "type": "number", "default": 3.0,
                     "min": 0.0, "max": 50.0},
}
EXAMPLE_OPTIONS = {name: rule["default"] for name, rule in PARAMETERS.items()}

# 反复过筛台账：同一校准批在同一台用不同筛网多次过筛，重叠筛段的报数来自同一堆珠，
# 因此各次过筛在同一筛孔上的累计报数必须一致；读数行给出待分档批的上报读数。
RANGE_COLUMNS = ("stage", "bench", "batch", "pass_id", "sample_id",
                 "lower_um", "upper_um", "bead_count", "d50_um", "source")
SIEVE, READING = "sieve", "reading"
ORIGINAL, LATE, MEASURED = "original", "late", "measured"

RANGE_PARAMETERS = {
    "fine_cut_um": PARAMETERS["fine_cut_um"],
    "coarse_cut_um": PARAMETERS["coarse_cut_um"],
}
RANGE_EXAMPLE_OPTIONS = {name: rule["default"] for name, rule in RANGE_PARAMETERS.items()}

RANGE_PROJECT = {
    "id": "yangyang-bead-quantiles-ranges",
    "title": "蚀刻磨料玻璃珠反复过筛换算范围",
    "direction": "反复过筛累计锚点区间换算",
    "method": "累计报数约束下的分位区间与逐档复筛",
    "entities": "反复过筛台账、换算范围、复筛单",
    "dataset_name": "yangyang-bead-quantiles-ranges-demo",
}


def validate_options(options: dict) -> dict[str, float]:
    if not isinstance(options, dict):
        raise ValueError("分析选项必须是对象")
    unknown = options.keys() - PARAMETERS.keys()
    if unknown:
        raise ValueError(f"未知分析选项：{', '.join(sorted(map(str, unknown)))}")
    resolved = {}
    for name, rule in PARAMETERS.items():
        value = options.get(name, rule["default"])
        if type(value) not in (int, float) or not rule["min"] <= value <= rule["max"]:
            raise ValueError(f"{name} 必须是 {rule['min']:g} 至 {rule['max']:g} 范围内的有限数值")
        resolved[name] = float(value)
    if resolved["fine_cut_um"] >= resolved["coarse_cut_um"]:
        raise ValueError("细档上界必须小于粗档起点")
    return resolved
