import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

pyzed_data, pyzed_binaries, pyzed_hidden = collect_all("pyzed")

a = Analysis(
    ["ybalance.py"],
    binaries=pyzed_binaries,
    # pyzed 的版本資訊留著，環境檢查用它比對電腦裝的 ZED SDK 版本。
    datas=pyzed_data + copy_metadata("pyzed") + [("speak.ps1", "."), ("listen.ps1", ".")],
    hiddenimports=pyzed_hidden,
    excludes=["OpenGL", "OpenGL_accelerate", "Cython", "requests"],
)

# 相機、AI、CUDA 的 DLL 一律用電腦上安裝的 ZED SDK，不放進套件，避免版本不一致。
zed_sdk_root = Path(os.environ.get("ZED_SDK_ROOT_DIR", r"C:\Program Files (x86)\ZED SDK"))
a.binaries = [
    item for item in a.binaries
    if not Path(item[1]).is_relative_to(zed_sdk_root)
    and Path(item[0]).name.lower() not in {"sl_zed64.dll", "sl_ai64.dll"}
]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="YBalance", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="YBalance")
