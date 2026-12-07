"""Stored full-text vectors preserve search results and track source edits."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from db.engine import engine
from db.schema import Capture, MemoryFactCard


@pytest.fixture
def session():
    if engine.url.database != 'byb_memory_repair_test_20261015':
        pytest.skip('Requires disposable restore byb_memory_repair_test_20261015')
    with Session(engine) as connection:
        columns = connection.execute(text("""SELECT table_name
            FROM information_schema.columns
            WHERE table_schema='public' AND column_name='simple_search_vector'
              AND table_name IN ('capture','memoryfactcard')""")).scalars().all()
        assert set(columns) == {'capture', 'memoryfactcard'}, 'Apply the search-vector migration first'
        try:
            yield connection
        finally:
            connection.rollback()


def capture(session, content, day=0):
    row = Capture(raw_content=content, source='search-vector-test', user_id='search-vector-test',
                  created_at=datetime(2026, 1, 1) + timedelta(days=day))
    session.add(row)
    session.flush()
    return row


def card(session, source, content, aliases=None):
    row = MemoryFactCard(source_capture_id=source.id, content=content, aliases_text=aliases,
                         embedding=[0.0] * 384, created_at=source.created_at)
    session.add(row)
    session.flush()
    return row


def matches(session, table, row_id, query):
    assert table in {'capture', 'memoryfactcard'}
    return session.execute(text(f"""SELECT simple_search_vector @@ to_tsquery('simple', :query)
        FROM {table} WHERE id=:id"""), dict(query=query, id=row_id)).scalar_one()


def test_capture_insert_and_edit_preserve_phrase_positions(session):
    source = capture(session, 'Calibration uses a green cable and a green cable adapter.')
    assert matches(session, 'capture', source.id, 'green <-> cable')
    assert not matches(session, 'capture', source.id, 'violet <-> wire')

    source.raw_content = 'Calibration now uses a violet wire.'
    session.add(source)
    session.flush()
    assert matches(session, 'capture', source.id, 'violet <-> wire')
    assert not matches(session, 'capture', source.id, 'green | cable')


def test_card_content_and_nullable_alias_edits_refresh_search(session):
    source = capture(session, 'The classroom recording procedure.')
    fact = card(session, source, 'Connect the green cable.', aliases=None)
    assert matches(session, 'memoryfactcard', fact.id, 'green <-> cable')
    assert not matches(session, 'memoryfactcard', fact.id, 'usb <-> lead')

    fact.aliases_text = 'amplifier\nUSB lead'
    session.add(fact)
    session.flush()
    assert matches(session, 'memoryfactcard', fact.id, 'usb <-> lead')
    assert matches(session, 'memoryfactcard', fact.id, 'green <-> cable')

    fact.content = 'Connect the violet wire.'
    session.add(fact)
    session.flush()
    assert matches(session, 'memoryfactcard', fact.id, 'violet <-> wire')
    assert matches(session, 'memoryfactcard', fact.id, 'usb <-> lead')
    assert not matches(session, 'memoryfactcard', fact.id, 'green | cable')

    fact.aliases_text = None
    session.add(fact)
    session.flush()
    assert not matches(session, 'memoryfactcard', fact.id, 'usb | lead | amplifier')
    assert matches(session, 'memoryfactcard', fact.id, 'violet <-> wire')


@pytest.mark.parametrize('query', [
    'green | cable', 'classroom & amplifier', 'green <-> cable',
    'usb | lead', 'violet | calibration', 'absenttoken',
])
def test_stored_vectors_preserve_matching_and_rank_order(session, query):
    contents = [
        'The green cable green cable calibrates the classroom amplifier.',
        'Classroom calibration connects a green shielded cable to the amplifier.',
        'Shipping checks the package label before dispatch.',
        'Calibration uses a violet wire next to the amplifier.',
    ]
    sources = [capture(session, content, day=i) for i, content in enumerate(contents)]
    facts = [card(session, source, content, aliases)
             for source, content, aliases in zip(sources, contents, [None, 'USB lead\nclassroom', '', 'violet wire'])]
    for table, ids, original in [
        ('capture', [row.id for row in sources], "to_tsvector('simple',coalesce(raw_content,''))"),
        ('memoryfactcard', [row.id for row in facts],
         "to_tsvector('simple',coalesce(content,'') || ' ' || coalesce(aliases_text,''))"),
    ]:
        def ranked(vector):
            return session.execute(text(f"""SELECT id,ts_rank_cd({vector},to_tsquery('simple',:query)) AS rank
                FROM {table} WHERE id=ANY(:ids) AND {vector} @@ to_tsquery('simple',:query)
                ORDER BY rank DESC,created_at DESC,id DESC"""), dict(query=query, ids=ids)).all()

        assert ranked('simple_search_vector') == ranked(original)
