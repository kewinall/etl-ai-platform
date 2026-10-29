import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from parser_reconcile import stopped_evidence


def test_host_stop_evidence_requires_real_stopped_owned_container():
    row={'Id':'synthetic-id','Config':{'Labels':{'com.docker.compose.project':'etl-ai-trial','com.docker.compose.service':'parser'}},
         'State':{'Running':False,'Pid':0,'Status':'exited','FinishedAt':'2026-10-29T00:00:00Z'}}
    assert stopped_evidence([row])[0]['container']=='synthetic-id'
    with pytest.raises(RuntimeError):
        stopped_evidence([])
    for change in ({'Running':True},{'Pid':15},{'Status':'restarting'}):
        with pytest.raises(RuntimeError):
            stopped_evidence([{**row,'State':{**row['State'],**change}}])
    with pytest.raises(RuntimeError):
        stopped_evidence([{**row,'Config':{'Labels':{'com.docker.compose.project':'other'}}}])
