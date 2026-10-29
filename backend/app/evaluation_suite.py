"""Trusted sample test orchestration, distinct from human oracle confirmation."""
from typing import get_args

from app.contracts import DomainError, digest
from app.design_contract import Design, preview
from app.design_evaluation import compare, evaluate
from app.testset_contract import DataError, TestPlan


def run_suite(payload):
    design=Design.model_validate(payload['design'])
    plan=TestPlan.model_validate(payload['plan'])
    # Configuration errors are never accepted as an expected case failure.
    static=preview(design,payload['contracts'])
    results=[]
    for case in plan.cases:
        try:
            actual=evaluate(design,payload['contracts'],case.samples)
        except DomainError as error:
            if error.code not in get_args(DataError):
                raise
            passed=case.expected.kind=='ERROR' and case.expected.code==error.code
            result={'id':case.id,'status':'PASS' if passed else 'FAIL','actual_error':error.code,
                    'details':error.details,'sample_digest':digest(case.samples)}
        else:
            if case.expected.kind=='ROWS':
                comparison=compare(case.expected.rows,actual['rows'],design.target.fields,case.expected.ordered)
                result={'id':case.id,'status':comparison['status'],'comparison':comparison}
            else:
                result={'id':case.id,'status':'FAIL','actual_error':None,'reason':'EXPECTED_ERROR_NOT_RAISED'}
            # Full rows remain reconstructible from the immutable inputs; keep receipts bounded.
            result.update({key:actual[key] for key in ('result_digest','output_digest','row_count','sample_digest')})
        results.append(result)
    return {'status':'PASS' if all(r['status']=='PASS' for r in results) else 'FAIL',
            'sample_only':True,'execution_ready':False,'design_digest':static['design_digest'],
            'preview_digest':static['preview_digest'],'testset_digest':digest(plan.model_dump()),'cases':results}
