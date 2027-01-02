import pytest,sqlite3,json
from app.contracts import DomainError
from app.source_contracts import ContractInput
from app.source_xlsx import inspect_xlsx
from app.source_types import SourceField
class Probe:
    def seek(self,*a):raise EOFError
def contract(n):return ContractInput(name="s",data_nature="d",format="XLSX",sheet_name=n,fields=[dict(name="f",type="STRING")])
def test_a():
    x='😀😀😀😀😀😀😀😀😀😀😀😀😀😀😀😀'
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good='😀😀😀😀😀😀😀😀😀😀😀😀😀😀😀a'
    with pytest.raises(ValueError):contract(x)
    with pytest.raises(DomainError) as e:inspect_xlsx(Probe(),[SourceField("f","STRING")],sheet_name=x)
    assert (e.value.code,e.value.status)==("XLSX_RANGE_INVALID",422)
    for n in (good,None):
        assert contract(n)
        with pytest.raises(EOFError):inspect_xlsx(Probe(),[SourceField("f","STRING")],sheet_name=n)
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
def test_b():
    x='😀aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good='😀😀😀😀😀😀😀😀😀😀😀😀😀😀😀a'
    with pytest.raises(ValueError):contract(x)
    with pytest.raises(DomainError) as e:inspect_xlsx(Probe(),[SourceField("f","STRING")],sheet_name=x)
    assert (e.value.code,e.value.status)==("XLSX_RANGE_INVALID",422)
    for n in (good,None):
        assert contract(n)
        with pytest.raises(EOFError):inspect_xlsx(Probe(),[SourceField("f","STRING")],sheet_name=n)
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
