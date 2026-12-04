import os
import sys
from pathlib import Path

APP_FOLDER = "QMA MoneyGuard"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_data_dir() -> Path:
    override = os.environ.get("QMA_DATA_DIR")
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path
    xdg_override = os.environ.get("XDG_DATA_HOME")
    if xdg_override:
        root = Path(xdg_override)
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = root / APP_FOLDER
    path.mkdir(parents=True, exist_ok=True)
    return path


def resource_root() -> Path:
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root)
    source_root = Path(__file__).resolve().parents[2]
    if (source_root / "alembic.ini").is_file():
        return source_root
    working_root = Path.cwd()
    return working_root if (working_root / "alembic.ini").is_file() else source_root


def configure_desktop_environment() -> Path:
    data_dir = app_data_dir()
    os.environ["QMA_ENVIRONMENT"] = "desktop"
    os.environ["QMA_DATABASE_URL"] = f"sqlite:///{(data_dir / 'moneyguard.db').as_posix()}"
    os.environ["QMA_DOCUMENT_DIR"] = str(data_dir / "documents")
    os.environ["QMA_LOCK_FILE"] = str(data_dir / "app-lock.json")
    os.environ["QMA_LICENSE_FILE"] = str(data_dir / "license.json")
    os.environ["QMA_BACKUP_SCHEDULE_FILE"] = str(data_dir / "backup-schedule.json")
    return data_dir


def document_store_dir() -> Path:
    path = Path(os.environ.get("QMA_DOCUMENT_DIR", "data/documents"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def initialize_database() -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import select

    root = resource_root()
    ini_path = root / "alembic.ini"
    migrations_path = root / "migrations"
    config = Config(str(ini_path))
    config.set_main_option("script_location", str(migrations_path))
    command.upgrade(config, "head")

    from qma_moneyguard.catalog import CATEGORIES
    from qma_moneyguard.db import Category, SessionLocal

    with SessionLocal() as session:
        existing = set(session.scalars(select(Category.code)).all())
        for code, name, parent_code, nature, is_income in CATEGORIES:
            if code not in existing:
                session.add(
                    Category(
                        code=code,
                        name=name,
                        parent_code=parent_code,
                        nature=nature,
                        is_income=is_income,
                        is_system=True,
                    )
                )
        session.commit()
