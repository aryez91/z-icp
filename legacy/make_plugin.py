"""Writes legacy/build/ZIcpLegacy.txt: the ZScript template with this Z-ICP folder filled in.

    python legacy/make_plugin.py          (install_legacy.bat runs this)

ZScript cannot find out where Z-ICP lives, so the paths are written into the script. Run it
again (or install_legacy.bat) after moving the Z-ICP folder, then load the new script.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def build(root: str = ROOT, out_dir: str = None) -> str:
    root = os.path.abspath(root)
    legacy_dir = os.path.join(root, "work", "legacy")
    helper = os.path.join(root, "legacy", "start_helper.bat")
    for p in (legacy_dir, helper):
        if '"' in p or len(p) > 200:
            raise SystemExit(f"This folder path cannot be used from ZScript (quotes or too long):\n{p}")
    os.makedirs(legacy_dir, exist_ok=True)
    with open(os.path.join(HERE, "ZIcpLegacy.template.txt"), "r", encoding="utf-8") as f:
        text = f.read()
    text = text.replace("@@LEGACY_DIR@@", legacy_dir).replace("@@HELPER_BAT@@", helper)
    out_dir = out_dir or os.path.join(HERE, "build")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "ZIcpLegacy.txt")
    enc = "mbcs" if os.name == "nt" else "utf-8"  # ZBrush reads scripts in the ANSI code page
    with open(out, "w", encoding=enc, errors="strict", newline="\r\n") as f:
        f.write(text)
    return out


if __name__ == "__main__":
    try:
        print("Wrote", build())
    except UnicodeEncodeError:
        sys.exit("The Z-ICP folder path has characters ZBrush cannot read. Move Z-ICP to a "
                 "plain path such as D:\\Tools\\Z-ICP and run install_legacy.bat again.")
