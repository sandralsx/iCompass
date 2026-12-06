import hashlib
import json
from pathlib import Path


def load_skill(name):
    if name not in {'research-program', 'compare-programs', 'prepare-application', 'write-document'}:
        raise ValueError('Unknown business skill.')
    folder = Path(__file__).parent / name
    text = (folder / 'SKILL.md').read_text(encoding='utf-8')
    # JSON is valid YAML frontmatter and needs no additional runtime parser dependency.
    if not text.startswith('---\n'):
        raise ValueError('Business SKILL.md must start with frontmatter.')
    header, separator, instructions = text[4:].partition('\n---\n')
    if not separator:
        raise ValueError('Business SKILL.md frontmatter is not closed.')
    frontmatter = json.loads(header)
    if frontmatter['name'] != name:
        raise ValueError('Business skill name must match its directory.')
    manifest = {'name': name, **frontmatter['metadata']}
    manifest['instructions'] = instructions
    # Preserve deployed checkpoint identities: only the packaging has changed.
    # Discovery descriptions do not change the execution contract of a skill.
    content = (
        instructions
        if name == 'research-program'
        else json.dumps([manifest, instructions], sort_keys=True)
    )
    manifest['content_hash'] = hashlib.sha256(content.encode()).hexdigest()
    manifest['description'] = frontmatter['description']
    return manifest
