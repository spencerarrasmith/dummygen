"""Makes dummygen.pyz, the whole tool in one file, for a computer without this repository.

    python tests/pack.py
"""
import shutil
import tempfile
import zipapp
from pathlib import Path

root = Path(__file__).parents[1]
with tempfile.TemporaryDirectory() as folder:
    package = Path(folder) / "dummygen"; package.mkdir()
    for f in root.glob("*.py"): shutil.copy(f, package)
    zipapp.create_archive(folder, root / "dummygen.pyz", main="dummygen.__main__:main", compressed=True)
print(root / "dummygen.pyz")
