"""Build the shared React UI and a standalone Windows executable."""
import json
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"


def main():
    if os.name != "nt":
        raise SystemExit("Build DataView.exe on Windows.")
    npm = shutil.which("npm.cmd")
    if not npm:
        raise SystemExit("Node.js 24 and npm are required for building.")
    # The build uses the installed Node. End users do not need Node or Python.
    subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=DESKTOP, check=True)
    subprocess.run([npm, "run", "build"], cwd=DESKTOP, check=True)
    package()


def package(output=None):
    ui = DESKTOP / "ui-dist"
    if not (ui / "index.html").is_file():
        raise SystemExit("Build the desktop UI first.")
    license_dir = ui / "licenses"
    license_dir.mkdir(exist_ok=True)
    for name in ("@fontsource-variable/manrope", "@fontsource/ibm-plex-sans-thai", "react", "react-dom"):
        source = DESKTOP / "node_modules" / name / "LICENSE"
        if source.is_file():
            shutil.copyfile(source, license_dir / (name.replace("/", "-").replace("@", "") + ".txt"))
    pdf_license = next(path for path in distribution("pypdf").files if path.name == "LICENSE")
    shutil.copyfile(pdf_license.locate(), license_dir / "pypdf.txt")
    from PIL import Image, ImageDraw
    assets = DESKTOP / "assets"
    assets.mkdir(exist_ok=True)
    icon = assets / "dataview.ico"
    picture = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(picture)
    draw.rounded_rectangle((8, 8, 248, 248), radius=62, fill="#087d70")
    for x, top in ((72, 126), (128, 70), (184, 102)):
        draw.line((x, top, x, 184), fill="white", width=15)
        draw.ellipse((x-7, top-7, x+7, top+7), fill="white")
        draw.ellipse((x-7, 177, x+7, 191), fill="white")
    picture.save(icon, sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
    release = Path(output) if output is not None else ROOT / "release"
    release.mkdir(exist_ok=True)
    build = ROOT / "build" / "desktop"
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
               "--name", "DataView", "--icon", str(icon),
               "--version-file", str(DESKTOP / "version_info.txt"),
               "--distpath", str(release), "--workpath", str(build / "work"),
               "--specpath", str(build / "spec"), "--paths", str(ROOT),
               "--add-data", str(ui) + ":desktop-ui",
               "--add-data", str(DESKTOP / "post_assets") + ":post-assets",
               "--collect-all", "webview", "--collect-all", "pythonnet",
               "--collect-all", "clr_loader", "--collect-all", "selenium",
               "--hidden-import", "webview.platforms.edgechromium",
               "--hidden-import", "webview.platforms.winforms"]
    for module in ("PyQt5", "PyQt6", "PySide2", "PySide6", "gi", "tkinter", "cefpython3"):
        command.extend(["--exclude-module", module])
    command.append(str(DESKTOP / "app.py"))
    subprocess.run(command, cwd=ROOT, check=True)
    readme = release / "อ่านก่อนใช้งาน.txt"
    readme.write_text((DESKTOP / "USER_GUIDE.txt").read_text(encoding="utf-8"), encoding="utf-8-sig")
    archive = release / "DataView-Windows-x64.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.write(release / "DataView.exe", "DataView.exe")
        bundle.write(readme, readme.name)
    print(json.dumps({"exe": str(release / "DataView.exe"), "zip": str(archive), "bytes": (release / "DataView.exe").stat().st_size}))


if __name__ == "__main__":
    if sys.argv[1:] == ["--package-only"]:
        package()
    else:
        main()
