"""Install the recorder fix only if your files match the ones it was built from.

  python optional_recorder_fix/apply.py
"""
import hashlib
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EXPECTED = {
    "core/live_recorder.py": "7bcec1f558badef7ec177627e22c73b3e98ccd8744c7154081fa083bbf311786",
    "core/live_server.py": "d895f56a7c640b4b0e6b8144684b9998c72624a384894eda33e3b11362893ea0",
    "scripts/record_live.py": "db4dfacc7068c084d2156427e80536e8ecc4387cd72f0f815ae7122c7431a0ac",
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main() -> None:
    changed = []
    for name, original in EXPECTED.items():
        path = ROOT / name
        new = HERE / "files" / name
        if not path.exists() or digest(path) not in (original, digest(new)):
            changed.append(name)
    if changed:
        sys.exit("Nothing was changed. These files differ from the version I was given:\n  "
                 + "\n  ".join(changed) + "\nSend them to me and I will merge the fix.")
    for new in sorted((HERE / "files").rglob("*.py")):
        name = new.relative_to(HERE / "files")
        target = ROOT / name
        backup = HERE / "backup" / name
        if target.exists() and not backup.exists():
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(new, target)
        print(f"Updated {name.as_posix()}")
    print("Done. Originals are in optional_recorder_fix/backup/. Restart the recorder.")


if __name__ == "__main__":
    main()
