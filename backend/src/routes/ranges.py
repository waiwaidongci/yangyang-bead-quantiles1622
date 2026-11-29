from fastapi import APIRouter, Query
from fastapi.responses import Response

from src.controllers.dependencies import Actor, Admin, Db, Writer
from src.domain.fixtures import range_late_rows, range_rows
from src.domain.spec import RANGE_COLUMNS
from src.schemas.ranges import (
    AcceptOrder,
    LateSieve,
    MeasureOrder,
    RangeDatasetImport,
    RangeDatasetInfo,
    ReviewCreate,
    ReviewInfo,
    RunCreate,
    RangeRunInfo,
)
from src.services import ranges
from src.services.range_export import range_csv
from src.utils.csv_files import write_rows

router = APIRouter(prefix='/ranges')


@router.get('/datasets', response_model=list[RangeDatasetInfo])
def datasets(session: Db, actor: Actor):
    return ranges.list_datasets(session)


@router.get('/demo.csv')
def demo_template(actor: Writer):
    return Response(write_rows(RANGE_COLUMNS, range_rows(), protect_formulas=False),
                    media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="ranges-demo.csv"'})


@router.get('/demo-late.csv')
def demo_late_template(actor: Writer):
    return Response(write_rows(RANGE_COLUMNS, range_late_rows(), protect_formulas=False),
                    media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="ranges-demo-late.csv"'})


@router.get('/datasets/{dataset_id}')
def dataset_detail(dataset_id: int, session: Db, actor: Writer,
                   offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    dataset = ranges.get_dataset(session, dataset_id)
    return {**ranges.dataset_overview(dataset), 'rows': dataset.rows[offset:offset + limit]}


@router.post('/datasets', response_model=RangeDatasetInfo, status_code=201)
def insert_dataset(payload: RangeDatasetImport, session: Db, actor: Writer):
    return ranges.import_dataset(session, payload.name, payload.csv, actor.id)


@router.get('', response_model=list[RangeRunInfo])
def list_all(session: Db, actor: Actor):
    return ranges.list_runs(session, actor)


@router.post('', response_model=RangeRunInfo, status_code=201)
def create(payload: RunCreate, session: Db, actor: Writer):
    return ranges.create_run(session, payload, actor)


@router.get('/{run_id}')
def detail(run_id: int, session: Db, actor: Actor):
    return ranges.run_detail(session, run_id, actor)


@router.post('/{run_id}/late-records', response_model=RangeRunInfo)
def late_records(run_id: int, payload: LateSieve, session: Db, actor: Writer):
    return ranges.add_late_records(session, run_id, payload, actor)


@router.post('/{run_id}/orders/accept', response_model=RangeRunInfo)
def accept_order(run_id: int, payload: AcceptOrder, session: Db, actor: Writer):
    return ranges.accept_order(session, run_id, payload.sample_id, actor)


@router.post('/{run_id}/orders/measure', response_model=RangeRunInfo)
def measure_order(run_id: int, payload: MeasureOrder, session: Db, actor: Writer):
    return ranges.measure_order(session, run_id, payload.sample_id, payload.d50_um, actor)


@router.post('/{run_id}/review', response_model=ReviewInfo, status_code=201)
def review(run_id: int, payload: ReviewCreate, session: Db, actor: Admin):
    return ranges.review(session, run_id, payload, actor)


@router.get('/{run_id}/export/{key}')
def export(run_id: int, key: str, session: Db, actor: Actor):
    table = range_csv(session, run_id, key, actor)
    return Response(write_rows(table['columns'], table['rows']), media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="ranges-{run_id}-{key}.csv"'})
