import pytest,sqlite3,json
from app.contracts import DomainError
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx
from app.source_types import SourceField
class Probe:
    def read(self,*a):raise EOFError
    def seek(self,*a):raise EOFError
def test_a():
    x=['\ufeffid']
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good=['a\ufeffb']
    for f in (inspect_csv,inspect_xlsx):
        with pytest.raises(DomainError) as e:f(Probe(),[SourceField(n,"STRING") for n in x])
        assert (e.value.code,e.value.status)==("SOURCE_CONTRACT_INVALID",422)
        with pytest.raises(EOFError):f(Probe(),[SourceField(n,"STRING") for n in good])
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
def test_b():
    x=['z', '\ufeff']
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good=['a\ufeffb']
    for f in (inspect_csv,inspect_xlsx):
        with pytest.raises(DomainError) as e:f(Probe(),[SourceField(n,"STRING") for n in x])
        assert (e.value.code,e.value.status)==("SOURCE_CONTRACT_INVALID",422)
        with pytest.raises(EOFError):f(Probe(),[SourceField(n,"STRING") for n in good])
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
