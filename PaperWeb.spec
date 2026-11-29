from importlib.metadata import distribution
from pathlib import Path
from sys import base_prefix

from packaging.requirements import Requirement
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs


root = Path(SPECPATH)
datas = [
    (str(root / "paperweb" / "assets"), "paperweb/assets"),
    (str(root / "LICENSE"), "licenses/PaperWeb"),
    (str(root / "THIRD_PARTY_NOTICES.md"), "."),
]
datas += collect_data_files("citeproc")
datas += collect_data_files("pypdfium2_raw")
datas += collect_data_files("pypdfium2")
python_license = Path(base_prefix) / "LICENSE.txt"
if python_license.is_file():
    datas.append((str(python_license), "licenses/Python"))

packages = {
    "PySide6-Essentials", "shiboken6", "pypdfium2", "pypdf", "networkx", "scikit-learn", "numpy",
    "rapidfuzz", "bibtexparser", "citeproc-py", "matplotlib", "pyinstaller",
}
seen = set()
while packages:
    name = packages.pop()
    if name.lower() in seen:
        continue
    seen.add(name.lower())
    try:
        installed = distribution(name)
    except LookupError:
        continue
    for metadata in installed.requires or ():
        requirement = Requirement(metadata)
        if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
            packages.add(requirement.name)
    for entry in installed.files or ():
        parts = entry.parts
        if parts and parts[0].endswith(".dist-info") and (
            "licenses" in parts or entry.name.upper().startswith(("LICENSE", "COPYING", "NOTICE"))
        ):
            source = installed.locate_file(entry)
            if source.is_file():
                prefix = ("licenses", f"{name}-{installed.version}", *parts[1:-1])
                datas.append((str(source), str(Path(*prefix))))

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=collect_dynamic_libs("pypdfium2_raw"),
    datas=datas,
    hiddenimports=["pypdfium2_raw"],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "tkinter", "pytest", "IPython"],
    hooksconfig={"matplotlib": {"backends": ["Agg"]}},
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PaperWeb",
    console=False,
    icon=str(root / "paperweb" / "assets" / "paperweb.ico"),
    upx=False,
)
app = COLLECT(exe, a.binaries, a.datas, upx=False, name="PaperWeb")
