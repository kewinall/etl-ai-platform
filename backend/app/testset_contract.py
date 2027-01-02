"""Manual expected answers; no actual result may silently become the oracle."""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.design_contract import NodeId
from app.source_contracts import StrictInput

Value=str | bool | None
Rows=list[dict[str,Value]]
DataError=Literal['INTEGER_INVALID','INTEGER_OVERFLOW','DECIMAL_INVALID','DECIMAL_OVERFLOW',
    'DECIMAL_ROUNDING_REQUIRED','INTEGER_ROUNDING_REQUIRED','BOOLEAN_INVALID','DATE_INVALID',
    'DATETIME_INVALID','STRING_LENGTH_EXCEEDED','STRING_BYTES_EXCEEDED','DESIGN_NULL_NOT_ALLOWED',
    'DESIGN_LITERAL_TYPE','SOURCE_CELL_INVALID','JOIN_RIGHT_NOT_UNIQUE','JOIN_LEFT_NOT_UNIQUE',
    'DEDUP_NULL_KEY','DEDUP_UNRESOLVED_TIE','PREVIEW_ROW_FIELDS']


class ExpectedRows(StrictInput):
    kind: Literal['ROWS']
    rows: Rows
    ordered: bool = False


class ExpectedError(StrictInput):
    kind: Literal['ERROR']
    code: DataError


class Case(StrictInput):
    id: NodeId
    purpose: str = Field(min_length=1,max_length=4000)
    requirement_ids: list[NodeId] = Field(min_length=1)
    samples: dict[str,Rows]
    expected: Annotated[ExpectedRows | ExpectedError,Field(discriminator='kind')]


class TestPlan(StrictInput):
    schema_version: Literal[1] = 1
    cases: list[Case] = Field(min_length=1,max_length=100)

    @model_validator(mode='after')
    def unique_cases(self):
        for case in self.cases:
            if case.expected.kind == 'ROWS':
                for row in case.expected.rows:
                    for key in row:
                        if isinstance(key, str) and not key.strip():
                            raise ValueError('expected ROWS field keys must not be blank')
        if len({c.id for c in self.cases})!=len(self.cases):
            raise ValueError('duplicate test case IDs')
        return self
