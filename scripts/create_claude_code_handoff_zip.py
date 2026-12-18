"""Create a source-only Claude Code handoff ZIP from an explicit allowlist."""
from __future__ import annotations

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "handoff" / "claude_code_strategy_handoff.zip"
SUPPLEMENTAL_OUTPUT = ROOT / "handoff" / "claude_code_strategy_remaining_python.zip"
SOURCE_DIRECTORIES = ("analysis", "app", "config", "core", "scripts", "strategies", "tests")
FILES = (
    Path("handoff") / "claude_code_strategy_brief.md",
    Path("scripts") / "create_claude_code_handoff_zip.py",
    Path("requirements.txt"),
    Path("FileStructure.md"),
    Path(".env.example"),
    Path("app") / "main_portal.py",
    Path("app") / "streamlit_app.py",
    Path("analysis") / "__init__.py",
    Path("analysis") / "backtest.py",
    Path("analysis") / "indicators.py",
    Path("config") / "__init__.py",
    Path("config") / "settings.py",
    Path("core") / "__init__.py",
    Path("core") / "client.py",
    Path("core") / "live_chart.html",
    Path("core") / "history_catalog.py",
    Path("core") / "instruments.py",
    Path("core") / "market_data.py",
    Path("core") / "option_history.py",
    Path("strategies") / "__init__.py",
    Path("strategies") / "backtest_n.py",
    Path("strategies") / "backtest_orb_vwap_momentum.py",
    Path("strategies") / "contracts.py",
    Path("strategies") / "registry.py",
    Path("strategies") / "results.py",
    Path("tests") / "test_backtest.py",
    Path("tests") / "test_option_history.py",
    Path("tests") / "test_strategy_registry.py",
    Path("tests") / "test_strategy_results.py",
)


def _write_archive(output: Path, files: tuple[Path, ...] | list[Path]) -> Path:
    missing = [path.as_posix() for path in files if not (ROOT / path).is_file()]
    if missing:
        raise FileNotFoundError(
            "Cannot create handoff; required files are missing: " + ", ".join(missing)
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output.with_suffix(".zip.tmp")
    try:
        with ZipFile(temporary_output, "w", compression=ZIP_DEFLATED) as archive:
            for relative_path in files:
                archive.write(
                    ROOT / relative_path,
                    arcname=relative_path.as_posix(),
                )
        temporary_output.replace(output)
    finally:
        if temporary_output.exists():
            temporary_output.unlink()
    return output


def create_archive() -> Path:
    return _write_archive(OUTPUT, list(FILES))


def create_supplemental_archive() -> Path:
    """Package project Python files not already present in the primary handoff."""
    included = set(FILES)
    source_files = {
        path.relative_to(ROOT)
        for directory in SOURCE_DIRECTORIES
        for path in (ROOT / directory).rglob("*.py")
        if path.is_file()
    }
    source_files.update(path.relative_to(ROOT) for path in ROOT.glob("*.py"))
    # The live chart page is not Python but the project does not work without it.
    source_files.update(path.relative_to(ROOT) for path in (ROOT / "core").glob("*.html"))
    remaining = sorted(source_files - included, key=lambda path: path.as_posix())
    return _write_archive(SUPPLEMENTAL_OUTPUT, remaining)


if __name__ == "__main__":
    archive_path = create_archive()
    print(
        f"Created {archive_path.relative_to(ROOT)} with {len(FILES)} allowlisted files; "
        "local data and .env are excluded."
    )
    supplemental_path = create_supplemental_archive()
    with ZipFile(supplemental_path) as archive:
        supplemental_count = len(archive.namelist())
    print(
        f"Created {supplemental_path.relative_to(ROOT)} with "
        f"{supplemental_count} remaining Python files."
    )
