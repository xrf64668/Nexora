"""Native build: full bundled runtime, aria2 and corresponding upstream source."""
import os, subprocess, sys, platform, shutil, time, runpy
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
os.chdir(ROOT)
BIN=ROOT/"bin"; dist=ROOT/"dist"; output=ROOT/"release"; output.mkdir(exist_ok=True)
def cmd(*args): subprocess.run([str(x) for x in args],check=True)
def verify(executable,flag,report):
    try:cmd(executable,flag,report)
    finally:
        if report.exists():print(report.read_text(encoding="utf-8"),flush=True)
def main():
    version = runpy.run_path(str(ROOT / "nexora_version.py"))["VERSION"]
    cmd(sys.executable,"build/prepare.py")
    cmd(sys.executable,"build/icon.py")
    cmd(sys.executable,"-m","unittest","-v")
    source_report=output/"source-ui-selftest.json"
    try:cmd(sys.executable,"app.py","--ui-self-test",source_report)
    finally:
        if source_report.exists():print(source_report.read_text(encoding="utf-8"),flush=True)
    name="Nexora"
    args=[sys.executable,"-m","PyInstaller","--noconfirm","--clean","--windowed","--workpath",str(ROOT/".pyinstaller-work"),"--name",name,"--collect-data","certifi","--collect-data","customtkinter","--copy-metadata","tkinterdnd2"]
    args += ["--add-data",str(ROOT/"assets/icon.png")+":assets"]
    for p in sorted(BIN.iterdir()):
        if p.name=="README.txt": continue
        flag="--add-binary" if p.name=="aria2c" or p.suffix.lower() in (".exe",".dll") else "--add-data"
        args += [flag,str(p)+":bin"]
    if sys.platform=="win32":
        args+=["--onefile","--icon",str(ROOT/"assets/icon.ico")]
        cmd(*args,"app.py")
        exe=dist/f"{name}.exe"
        report=output/"windows-selftest.json"
        verify(exe,"--self-test",report)
        verify(exe,"--ui-self-test",output/"windows-ui-selftest.json")
        verify(exe,"--update-self-test",output/"windows-update-selftest.json")
        cmd(sys.executable,"test_app_install.py",exe)
        shutil.copy2(exe,output/f"Nexora-{version}-Windows-x64.exe")
    elif sys.platform=="darwin":
        args+=["--onedir","--icon",str(ROOT/"assets/icon.icns"),"--osx-bundle-identifier","com.nexora.app","--target-arch",platform.machine()]
        cmd(*args,"app.py")
        app=dist/f"{name}.app"
        report=output/"mac-selftest.json"
        verify(app/"Contents"/"MacOS"/name,"--self-test",report)
        verify(app/"Contents"/"MacOS"/name,"--ui-self-test",output/"mac-ui-selftest.json")
        verify(app/"Contents"/"MacOS"/name,"--update-self-test",output/"mac-update-selftest.json")
        cmd("codesign","--verify","--deep","--strict",app)
        # Ensure the copied aria2 has no unresolved absolute third-party dependencies.
        for p in app.rglob("*"):
            if p.name=="aria2c" and p.is_file() and not p.is_symlink():
                deps=subprocess.check_output(["otool","-L",str(p)],text=True)
                for line in deps.splitlines()[1:]:
                    dep=line.strip().split(" (",1)[0]
                    if dep.startswith("/") and not dep.startswith(("/usr/lib/","/System/Library/")):
                        raise RuntimeError("External aria2 dependency: "+dep)
        staging=ROOT/"dmg-stage"
        if staging.exists(): shutil.rmtree(staging)
        staging.mkdir(); cmd("ditto",app,staging/app.name)
        (staging/"Applications").symlink_to("/Applications")
        dmg=output/f"Nexora-{version}-macOS-{platform.machine()}.dmg"
        if dmg.exists(): dmg.unlink()
        cmd("hdiutil","create","-volname","Nexora","-srcfolder",staging,"-format","UDZO","-ov",dmg)
        for attempt,delay in enumerate((0,3,5,10)):
            if delay:time.sleep(delay)
            verification=subprocess.run(["hdiutil","verify",str(dmg)],capture_output=True,text=True)
            print(verification.stdout,verification.stderr,flush=True)
            if verification.returncode==0:break
            if attempt==3 or "resource temporarily unavailable" not in (verification.stdout+verification.stderr).lower():
                verification.check_returncode()
    else: raise RuntimeError("Native OS required")
if __name__=="__main__": main()
