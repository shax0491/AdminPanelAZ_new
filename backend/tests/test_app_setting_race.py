"""Два запроса на чистой базе одновременно создают одну настройку: оба завершаются без ошибки."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services import app_setting_store as store


def test_setting_created_by_another_request_is_overwritten(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'panel.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    with session() as first, session() as second:
        real_query = second.query

        def query_then_lose_the_race(*args):
            second.query = real_query
            query = real_query(*args)
            real_filter = query.filter

            class Late:
                def filter(self, *conditions):
                    assert real_filter(*conditions).first() is None
                    second.rollback()
                    store._set_setting(first, "active_node_id", "1", commit=True)
                    return self

                def first(self):
                    return None

            return Late()

        monkeypatch.setattr(second, "query", query_then_lose_the_race)
        store._set_setting(second, "active_node_id", "2", commit=True)
        assert store._get_setting(second, "active_node_id") == "2"
    engine.dispose()
