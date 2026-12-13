"""Z-ICP diagnosis: what the server's Python can load. diagnose.bat runs this and opens the
report (diagnose.txt in the Z-ICP folder) so it can be sent along with a bug report."""
import importlib
import importlib.metadata as md
import os
import platform
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _own_python():
    """True when server\\.venv was built from Z-ICP's own Python (install.bat 1.4.0 and later),
    not from a Python installed on the PC."""
    n = lambda p: os.path.normcase(os.path.realpath(p))
    return n(sys.base_prefix) == n(os.path.join(ROOT, "server", "python"))


def main(out_path):
    lines = [f"Z-ICP diagnosis   folder: {ROOT}",
             f"Python {sys.version}",
             f"executable: {sys.executable}",
             f"prefix: {sys.prefix}   (in server\\.venv: {sys.prefix != sys.base_prefix})",
             f"base Python: {sys.base_prefix}   (Z-ICP's own server\\python: {_own_python()})",
             f"System: {platform.platform()}   64-bit: {sys.maxsize > 2**32}", ""]
    for name in ("numpy", "scipy", "open3d"):
        try:
            dist = md.version(name)
        except md.PackageNotFoundError:
            dist = None
        try:
            mod = importlib.import_module(name)
            lines.append(f"{name} {dist or '?'}: loads OK ({getattr(mod, '__file__', '')})")
        except ModuleNotFoundError as e:
            if dist is None and getattr(e, "name", "") == name:
                lines.append(f"{name}: NOT INSTALLED in this Python. Run install.bat again and "
                             "look for errors in its pip step.")
                continue
            lines.append(f"{name} {dist or '?'}: installed but FAILS TO LOAD:")
            lines += ["    " + l for l in traceback.format_exc().rstrip().splitlines()]
        except BaseException:
            lines.append(f"{name} {dist or '?'}: installed but FAILS TO LOAD:")
            lines += ["    " + l for l in traceback.format_exc().rstrip().splitlines()]
    if os.name == "nt":
        lines.append("")
        try:  # open3d's Windows build needs AVX2; "DLL initialization routine failed" without it
            import ctypes
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            cpu = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
            has = ctypes.windll.kernel32.IsProcessorFeaturePresent
            lines.append(f"CPU: {cpu}   AVX: {'yes' if has(39) else 'NO'}   "
                         f"AVX2: {'yes' if has(40) else 'NO'}")
        except Exception as e:
            lines.append(f"CPU: could not read ({e})")
        try:
            import subprocess
            gpu = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "Get-CimInstance Win32_VideoController | ForEach-Object "
                                  "{ $_.Name + '  driver ' + $_.DriverVersion }"],
                                 capture_output=True, text=True, timeout=30).stdout.strip()
            lines += [f"GPU: {g.strip()}" for g in gpu.splitlines() if g.strip()] or ["GPU: ?"]
        except Exception as e:
            lines.append(f"GPU: could not read ({e})")
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64")
            lines.append(f"Visual C++ runtime x64: {winreg.QueryValueEx(k, 'Version')[0]}")
        except OSError:
            lines.append("Visual C++ runtime x64: NOT FOUND in the registry")
        sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        for dll in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
            hits = [d for d in os.environ.get("PATH", "").split(os.pathsep)
                    if d and os.path.isfile(os.path.join(d, dll))]
            lines.append(f"{dll}: System32 {'yes' if os.path.isfile(os.path.join(sysdir, dll)) else 'NO'}"
                         f";  on PATH in: {hits[:5]}")
    try:
        lines += ["", "config.json: " + open(os.path.join(ROOT, "config.json")).read().strip()]
    except OSError:
        lines += ["", "config.json: missing (install.bat not run?)"]
    log = os.path.join(ROOT, "work", "legacy", "helper.log")
    if os.path.isfile(log):
        lines += ["", "last lines of work\\legacy\\helper.log:"]
        lines += [l[:300] for l in open(log, encoding="utf-8", errors="replace").read().splitlines()[-8:]]
    text = "\n".join(lines) + "\n"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "diagnose.txt"))
