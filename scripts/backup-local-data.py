"""Consistent, additive backup before the workflow schema is first enabled."""

from pathlib import Path
from datetime import datetime
import sqlite3, json

ROOT = Path(__file__).resolve().parents[1]
source = ROOT / 'backend/data'
target = ROOT / 'backups' / ('before-workflow-release-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
target.mkdir(parents=True)
items = []
for file in source.rglob('*'):
    if not file.is_file() or file.suffix not in {'.db', '.sqlite'}:
        continue
    relative = file.relative_to(source)
    out = target / relative
    out.parent.mkdir(parents=True, exist_ok=True)
    with (
        sqlite3.connect(file.as_uri() + '?mode=ro', uri=True) as original,
        sqlite3.connect(out) as saved,
    ):
        original.backup(saved)
    items.append(str(relative))
(target / 'manifest.json').write_text(
    json.dumps(
        {'created': datetime.now().isoformat(), 'files': items}, ensure_ascii=False, indent=2
    ),
    encoding='utf-8',
)
print(json.dumps({'backup_directory': str(target), 'sqlite_files': len(items)}, ensure_ascii=False))
