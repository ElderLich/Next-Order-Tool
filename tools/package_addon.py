from __future__ import annotations

import argparse
from pathlib import Path
import zipfile


PACKAGE_NAME = "next_order_importer"
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def _iter_package_files(repo_root: Path):
    package_dir = repo_root / PACKAGE_NAME
    if not package_dir.is_dir():
        raise SystemExit(f"missing addon package folder: {package_dir}")

    for path in sorted(package_dir.rglob("*")):
        rel = path.relative_to(repo_root)
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield path, rel.as_posix()

    for extra_name in ("README.md", "LICENSE", "LICENSE.txt"):
        extra = repo_root / extra_name
        if extra.is_file():
            yield extra, extra.name


def build_zip(repo_root: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, arcname in _iter_package_files(repo_root):
            zf.write(path, arcname)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build an installable Blender addon zip for Next Order Importer."
    )
    parser.add_argument(
        "--repo-root",
        default=Path(__file__).resolve().parents[1],
        type=Path,
        help="Repository root. Defaults to the parent of the tools folder.",
    )
    parser.add_argument(
        "--output",
        default=Path("dist") / f"{PACKAGE_NAME}.zip",
        type=Path,
        help="Output zip path.",
    )
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    output = args.output
    if not output.is_absolute():
        output = repo_root / output

    build_zip(repo_root, output)
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
