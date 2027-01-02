import pytest,sqlite3,json
from app.contracts import DomainError
from app.source_types import SourceField
from app.source_inference import Inference
def test_a():
    x='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good='字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字'
    with pytest.raises(DomainError) as e:SourceField(x,"STRING")
    assert (e.value.code,e.value.status)==("FIELD_NAME_INVALID",422)
    with pytest.raises(ValueError):Inference(["a",x])
    assert SourceField(good,"STRING") and Inference([good])
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
def test_b():
    x='中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中中'
    db=sqlite3.connect(":memory:")
    db.execute("create table staging(id integer primary key, payload text not null)")
    db.execute("insert into staging values(1,?)",(json.dumps(x),))
    x=json.loads(db.execute("select payload from staging").fetchone()[0])
    good='字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字字'
    with pytest.raises(DomainError) as e:SourceField(x,"STRING")
    assert (e.value.code,e.value.status)==("FIELD_NAME_INVALID",422)
    with pytest.raises(ValueError):Inference(["a",x])
    assert SourceField(good,"STRING") and Inference([good])
    db.rollback()
    assert not db.execute("select * from staging").fetchall()
    with db:db.execute("insert into staging values(1,?)",(json.dumps(good),))
    assert json.loads(db.execute("select payload from staging").fetchone()[0])==good
    db.close()
