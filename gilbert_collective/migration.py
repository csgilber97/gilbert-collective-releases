"""Import a local Collective SQLite export into a pristine installation."""
import sqlite3
import tempfile
from pathlib import Path

MAX_BACKUP = 64 * 1024 * 1024
BASE_TABLES = ('items', 'photos', 'moves', 'jobs', 'item_extra', 'ai_usage')
TABLES = BASE_TABLES + ('drive_scans',)

def import_backup(db, stream, size):
    if not 0 < size <= MAX_BACKUP:
        raise ValueError('Choose a SQLite backup no larger than 64 MiB.')
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'backup.sqlite3'
        remaining = size
        with p.open('wb') as f:
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError('Incomplete upload.')
                f.write(chunk)
                remaining -= len(chunk)
        with p.open('rb') as f:
            if f.read(16) != b'SQLite format 3\x00':
                raise ValueError('Choose the database backup downloaded from Collective.')
        src = sqlite3.connect(p.as_uri() + '?mode=ro&immutable=1', uri=True)
        try:
            src.execute('PRAGMA trusted_schema=OFF')
            src.execute('PRAGMA query_only=ON')
            schema = src.execute("SELECT name,type FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchall()
            source_tables = {name for name, kind in schema if kind == 'table'} - {'desktop_requests'}
            if source_tables not in (set(BASE_TABLES),set(TABLES)) or any(kind not in ('table','index') for name,kind in schema):
                raise ValueError('Unsupported backup schema. Export from Collective v0.2.x.')
            if src.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('Backup failed SQLite integrity check.')
            with db() as dest:
                dest.execute('BEGIN IMMEDIATE')
                if any(dest.execute('SELECT 1 FROM '+t+' LIMIT 1').fetchone() for t in TABLES):
                    raise ValueError('Import is allowed only into a completely empty installation. No records were changed.')
                dest.execute('PRAGMA defer_foreign_keys=ON')
                counts = {}
                for t in TABLES:
                    if t not in source_tables: continue
                    cols = [r[1] for r in dest.execute('PRAGMA table_info('+t+')')]
                    if [r[1] for r in src.execute('PRAGMA table_info('+t+')')] != cols:
                        raise ValueError('Backup columns do not match: '+t)
                    q = ','.join('"'+c+'"' for c in cols)
                    dest.executemany('INSERT INTO '+t+'('+q+') VALUES ('+','.join('?' for c in cols)+')', src.execute('SELECT '+q+' FROM '+t))
                    counts[t] = dest.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]
                dest.execute("UPDATE jobs SET state='review',detail='Imported unfinished job; verify physical output before retrying.' WHERE state IN ('queued','sending')")
                if dest.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('Backup contains invalid references. No records were changed.')
                return counts
        finally:
            src.close()
