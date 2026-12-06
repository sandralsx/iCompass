"""Single-file skills retain deployed checkpoint identities and live execution metadata."""

import json
from pathlib import Path

import pytest

from app.business_skills import loader


# Golden identities from the two-file deployment. Update only for intended rule changes.
@pytest.mark.parametrize(
    ('name', 'expected_hash', 'tools'),
    [
        (
            'research-program',
            '5ee90b7cc8eb809a82d9ecab273e01efb5bf729c7e2eefae24476b60c151f588',
            ['read_official_page', 'extract_requirements'],
        ),
        (
            'compare-programs',
            'dee11eec7a1e693f4d24837930fdf70d1bc9e05a1ad076aa7d327cf931219988',
            ['prepare_comparison'],
        ),
        (
            'prepare-application',
            '741cfe7afa1e7e6e7bc0595612c293057a082bbafcedd50f404a08d0cb00a214',
            ['prepare_material_plan'],
        ),
        (
            'write-document',
            '7a963523f58606df6bfe7a1eb5aa86f1f73592df3c0397e25a951d3bd2abd8cf',
            ['prepare_draft'],
        ),
    ],
)
def test_single_file_skill_preserves_existing_checkpoints(name, expected_hash, tools):
    skill = loader.load_skill(name)
    assert skill['content_hash'] == expected_hash
    assert skill['requested_tools'] == tools
    assert skill['instructions'] and skill['description']


def test_skill_edits_change_execution_permissions_and_checkpoint_identity(tmp_path, monkeypatch):
    original = loader.load_skill('compare-programs')
    text = (Path(loader.__file__).parent / 'compare-programs' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    header, _, instructions = text[4:].partition('\n---\n')
    frontmatter = json.loads(header)
    frontmatter['metadata']['requested_tools'] = ['replacement_tool']
    folder = tmp_path / 'compare-programs'
    folder.mkdir()
    (folder / 'SKILL.md').write_text(
        '---\n' + json.dumps(frontmatter) + '\n---\n' + instructions,
        encoding='utf-8',
    )
    monkeypatch.setattr(loader, '__file__', str(tmp_path / 'loader.py'))
    changed = loader.load_skill('compare-programs')
    assert changed['requested_tools'] == ['replacement_tool']
    assert changed['instructions'] == original['instructions']
    assert changed['content_hash'] != original['content_hash']
