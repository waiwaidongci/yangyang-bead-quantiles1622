from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, constr

from src.constants.workflow import Decision


class RangeDatasetImport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: Annotated[str, constr(strip_whitespace=True, min_length=2, max_length=140)]
    csv: str = Field(min_length=5, max_length=600_000)


class RangeDatasetInfo(BaseModel):
    id: int
    name: str
    checksum: str
    count: int


class RunCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    label: str = Field(min_length=2, max_length=140)
    dataset_id: int = Field(gt=0)
    settings: dict[str, Any] = Field(default_factory=dict, max_length=20)


class SegmentRow(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    pass_id: str = Field(min_length=1, max_length=80)
    lower_um: float | int | str
    upper_um: float | int | str
    bead_count: int | str


class LateSieve(BaseModel):
    """晚到补筛：可按台提交窄段；至少提供一台。"""

    model_config = ConfigDict(extra='forbid')
    test: list[SegmentRow] = Field(default_factory=list, max_length=200)
    reference: list[SegmentRow] = Field(default_factory=list, max_length=200)


class AcceptOrder(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sample_id: str = Field(min_length=1, max_length=80)


class MeasureOrder(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sample_id: str = Field(min_length=1, max_length=80)
    d50_um: float | int | str


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    decision: Decision
    note: str = Field(min_length=4, max_length=1000)


class ReviewInfo(ReviewCreate):
    run_id: int
    created_at: str


class RangeRunInfo(BaseModel):
    id: int
    label: str
    dataset_id: int
    created_at: str
    status: str
    settings: dict
    decision: str | None
    metrics: dict | None
    error: str | None
