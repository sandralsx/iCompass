"""The isolated interview preview can search both demo subject areas offline."""

from app.program_catalog import ProgramCatalog


def test_demo_catalog_seed_supports_finance_and_computer_search(tmp_path, monkeypatch):
    monkeypatch.setenv('ICOMPASS_DEMO_CATALOG', '1')
    catalog = ProgramCatalog(f'sqlite:///{tmp_path / "demo-catalog.sqlite"}')
    try:
        for query in ('computer science', 'finance'):
            rows = catalog.references({}, query, limit=30)
            assert len(rows) >= 10
            assert all(row['university'] and row['title'] for row in rows[:10])
        # Seeding is repeatable and preserves the same local catalogue.
        count = catalog.metadata()['reference_programs']
    finally:
        catalog.close()
    again = ProgramCatalog(f'sqlite:///{tmp_path / "demo-catalog.sqlite"}')
    try:
        assert again.metadata()['reference_programs'] == count
    finally:
        again.close()
