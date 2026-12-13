"""Gera dist/KWISATZ(.exe): `pip install pyinstaller && python build.py`."""

import os

import PyInstaller.__main__

sep = os.pathsep
PyInstaller.__main__.run(
    [
        "desktop.py", "--onefile", "--name", "KWISATZ", "--noconfirm",
        "--add-data", f"app/static{sep}app/static",
        "--add-data", f"alembic{sep}migrations",
        "--collect-submodules", "app",
        "--collect-submodules", "uvicorn",
        "--hidden-import", "logging.config",  # usado só por alembic/env.py
    ]
)
