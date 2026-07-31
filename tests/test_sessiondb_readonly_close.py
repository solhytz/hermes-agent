"""SessionDB read-only close regression coverage."""

from hermes_state import SessionDB


def _seed(tmp_path, rows=200):
    db = SessionDB(db_path=tmp_path / "state.db")
    db.create_session("s1", source="desktop")
    for i in range(rows):
        db.append_message(
            "s1", "user" if i % 2 == 0 else "assistant", content=f"m{i}"
        )
    db.close()
    return tmp_path / "state.db"


def test_readonly_close_skips_wal_checkpoint(tmp_path):
    path = _seed(tmp_path, rows=5)
    ro = SessionDB(db_path=path, read_only=True)
    executed = []
    real_execute = ro._conn.execute

    class _SpyConn:
        def execute(self, sql, *args, **kwargs):
            executed.append(sql)
            return real_execute(sql, *args, **kwargs)

        def close(self):
            return ro.__dict__["_real_conn"].close()

    ro.__dict__["_real_conn"] = ro._conn
    ro._conn = _SpyConn()
    ro.close()
    assert not any("wal_checkpoint" in sql.lower() for sql in executed)


def test_readwrite_close_still_checkpoints(tmp_path):
    path = _seed(tmp_path, rows=5)
    rw = SessionDB(db_path=path)
    executed = []
    real_execute = rw._conn.execute
    real_conn = rw._conn

    class _SpyConn:
        def execute(self, sql, *args, **kwargs):
            executed.append(sql)
            return real_execute(sql, *args, **kwargs)

        def close(self):
            return real_conn.close()

    rw._conn = _SpyConn()
    rw.close()
    assert any("wal_checkpoint" in sql.lower() for sql in executed)
