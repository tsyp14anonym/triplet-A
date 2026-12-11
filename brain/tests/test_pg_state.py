"""The Brain's state in Postgres (plan step S3.1): chosen by a DSN in the config, never with the password in it."""

import pytest
from pydantic import ValidationError

from brain.config import PartnersConfig, Policy
from brain.persistence import PgStateFile, StateFile, open_state


@pytest.mark.parametrize("field", [{"brain": {"state_file": "postgresql://brain:hunter2@db/brain"}},
                                   {"approval": {"path": "postgres://db/brain?password=hunter2"}}])
def test_a_password_in_a_postgres_dsn_is_refused(field):
    with pytest.raises(ValidationError, match="PGPASSWORD"):
        PartnersConfig.model_validate(field)
    with pytest.raises(ValidationError, match="PGPASSWORD"):
        Policy.model_validate({"orchestration": {"checkpoint_db": "postgresql://u:p@db/brain"}})


def test_a_dsn_opens_postgres_and_anything_else_a_sqlite_file(pg_db, tmp_path):
    pg, sqlite = open_state(pg_db("s")), open_state(tmp_path / "s.sqlite")
    assert isinstance(pg, PgStateFile) and type(sqlite) is StateFile
    assert pg.plan_db == pg_db("s") and sqlite.plan_db == str(tmp_path / "s.plan.sqlite")
    assert PartnersConfig.model_validate({"brain": {"state_file": "postgresql://brain@db/brain"}}).brain.state_file.startswith("postgresql://")
    pg.close()
    sqlite.close()


def test_compaction_keeps_the_same_rows_on_either_backend(state_at):
    state = open_state(state_at("s"))
    for n in range(1, 7):
        state.record("reading", {"reading": {"sensor_id": "cam", "sequence_no": n}})
    state.record("decision", {"decision_id": "dec-1", "proposal": {"incident_id": "inc-1"}})
    state.record("action", {"decision_id": "dec-1"})
    state.record("decision", {"decision_id": "dec-2", "proposal": {"incident_id": "inc-2"}})
    state.record("incident", {"id": "inc-1"})  # not a kind compaction drops
    state.compact(1, {"cam#2"}, {"inc-1"})
    state.save({"meta": {"saved_at": "x"}})

    kept = [(kind, payload) for kind, payload in open_state(state_at("s")).load()[1]]
    assert kept == [("reading", {"reading": {"sensor_id": "cam", "sequence_no": 2}}),
                    ("decision", {"decision_id": "dec-1", "proposal": {"incident_id": "inc-1"}}), ("action", {"decision_id": "dec-1"}),
                    ("incident", {"id": "inc-1"})]
    state.close()
