from fastapi import APIRouter

from src.domain.spec import RANGE_COLUMNS, RANGE_EXAMPLE_OPTIONS, RANGE_PROJECT, RANGE_PARAMETERS

router = APIRouter()


@router.get('/ranges/spec')
def range_spec():
    return {**RANGE_PROJECT, 'columns': RANGE_COLUMNS,
            'parameters': RANGE_PARAMETERS, 'example_options': RANGE_EXAMPLE_OPTIONS}
