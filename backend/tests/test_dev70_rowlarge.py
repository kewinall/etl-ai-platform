import pytest,sqlite3,json
from app.contracts import DomainError
from app.source_preview import Preview
from app.testset_contract import Case,TestPlan as Plan
def plan(r):
    return Plan(cases=[Case(id="t",purpose="ok",requirement_ids=["a"],samples={"s":[r]},expected={"kind":"ROWS","rows":[{"a":True}]})])
def test_a():
    x={str(i):None for i in range(129)}
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good={str(i):None for i in range(128)}
    p=Preview()
    before=(list(p),p.bytes,p.full)
    with pytest.raises(ValueError):p.append(x)
    assert (list(p),p.bytes,p.full)==before
    with pytest.raises(ValueError):plan(x)
    assert plan(good)
    p.append(good)
    assert len(p)==1
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
def test_b():
    x={str(i):True for i in range(130)}
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good={str(i):None for i in range(128)}
    p=Preview()
    before=(list(p),p.bytes,p.full)
    with pytest.raises(ValueError):p.append(x)
    assert (list(p),p.bytes,p.full)==before
    with pytest.raises(ValueError):plan(x)
    assert plan(good)
    p.append(good)
    assert len(p)==1
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
