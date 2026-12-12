import os
import subprocess
import sys
from pathlib import Path

from scripts.ceiling.klein_probe import TABLE, TABLE_SHA256, validate


def test_frozen_table():
    rows = validate(TABLE)
    assert len(rows) == 16 and len(TABLE_SHA256) == 64
    assert [r['seed'] for r in rows] == list(range(42101, 42109)) + list(range(42201, 42209))


def test_dry_run_and_missing_weights(tmp_path):
    script = Path(__file__).with_name('klein_probe.py')
    env = {**os.environ, 'ECHOTALES_KLEIN_DIR': str(tmp_path / 'missing')}
    assert subprocess.run([sys.executable, str(script), '--dry-run'], env=env, check=False).returncode == 0
    result = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, check=False)
    assert result.returncode != 0 and str(tmp_path / 'missing') in result.stderr
