#!/usr/bin/env python3
"""Daily backup of the database and photos. Keeps the newest 7."""
import os
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path

DATA = Path(os.environ.get("SP_DATA_DIR", "/var/lib/skinparadise"))
OUT = Path(os.environ.get("SP_BACKUP_DIR", "/var/backups/skinparadise"))
OUT.mkdir(mode=0o700, parents=True, exist_ok=True)

final = OUT / f"skinparadise-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
partial = final.with_suffix(".part")
with tempfile.TemporaryDirectory(dir=OUT) as tmp:
    copy = Path(tmp) / "shop.db"
    source, target = sqlite3.connect(DATA / "shop.db"), sqlite3.connect(copy)
    source.backup(target)  # safe while the site is running
    source.close()
    target.close()
    with tarfile.open(partial, "w:gz", compresslevel=1) as tar:
        tar.add(copy, "shop.db")
        tar.add(DATA / "uploads", "uploads")
partial.chmod(0o600)
partial.rename(final)
for old in sorted(OUT.glob("skinparadise-*.tar.gz"))[:-7]:
    old.unlink()
print(final)
