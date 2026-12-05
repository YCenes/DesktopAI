"""Fixed isolated bootstrap: one base interpreter, no venv redirector/.pth code."""
from pathlib import Path
import sys
import os

root=Path(__file__).resolve().parents[4]
source=root/'apps'/'backend'/'src'
packages=root/'.venv'/'Lib'/'site-packages'
if len(sys.argv)!=1 or not source.is_dir() or not packages.is_dir():
    raise SystemExit(2)
# Only application-owned locations; no user inputs, cwd, PYTHONPATH or .pth.
sys.path[:0]=[str(source),str(packages),str(packages/'win32'),str(packages/'win32'/'lib')]
# Pinned pywin32's loader is required by Windows SDK dependencies. Load only
# its fixed DLL directory; do not execute a .pth or a user-selected bootstrap.
dll_directory=os.add_dll_directory(str(packages/'pywin32_system32'))
import anyio
from nova.mcp_demo_server import main

if __name__=='__main__':anyio.run(main)
