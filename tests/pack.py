"""Makes dummygen.pyz, the whole tool in one file, so that an update can't leave old files behind."""
import shutil
import tempfile
import zipapp
from pathlib import Path

root = Path(__file__).parents[1]
with tempfile.TemporaryDirectory() as folder:
    shutil.copytree(root / "dummygen", Path(folder) / "dummygen", ignore=shutil.ignore_patterns("__pycache__"))
    zipapp.create_archive(folder, root / "dummygen.pyz", main="dummygen.__main__:main", compressed=True)
