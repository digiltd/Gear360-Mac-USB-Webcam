# PyInstaller spec for Gear360.app (macOS arm64). Build with packaging/build_app.sh.
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas = [("../web", "web"), ("../assets", "assets")]
binaries = []
hiddenimports = ["tkinter", "gear360_webcam", "gui.app", "gui.runner"]

for pkg in ["av", "cv2", "syphon", "aiortc", "aioice", "pylibsrtp", "libusb_package",
            "pyvirtualcam", "objc", "Metal", "Cocoa", "OpenGL", "AppKit", "Foundation"]:
    try:
        d, b, h = collect_all(pkg)
        datas += d; binaries += b; hiddenimports += h
    except Exception as e:
        print(f"[spec] skipping {pkg}: {e}")
binaries += collect_dynamic_libs("libusb_package")

a = Analysis(["../app_main.py"], pathex=[".."], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Gear360",
          console=False, target_arch="arm64")
coll = COLLECT(exe, a.binaries, a.datas, name="Gear360")
app = BUNDLE(coll, name="Gear360.app", bundle_identifier="net.digisam.gear360",
             icon="Gear360.icns",
             info_plist={
                 "CFBundleDisplayName": "Gear360",
                 "LSMinimumSystemVersion": "12.0",
                 "NSHighResolutionCapable": True,
                 "NSLocalNetworkUsageDescription":
                     "Gear360 serves the VR stream to a headset on your local network.",
             })
