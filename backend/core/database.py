# core/database.py
import sys
import os
import logging
import traceback
from typing import Generator, Optional

import chardet
from sqlalchemy import create_engine, MetaData, event, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from contextlib import contextmanager

from alembic.config import Config
from core.config import settings

# Force utf-8 on Windows (console IO)
if sys.platform.startswith("win"):
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

logger = logging.getLogger(__name__)

# Correct naming convention tokens expected by SQLAlchemy
naming_convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=naming_convention)
Base = declarative_base(metadata=metadata)


def _get_database_url_from_settings() -> Optional[str]:
    try:
        val = getattr(settings, "DATABASE_URL", None)
        if val:
            return str(val)
    except UnicodeDecodeError as ude:
        logger.warning("settings.DATABASE_URL raised UnicodeDecodeError: %s", ude)
        logger.debug(traceback.format_exc())
    except Exception as e:
        logger.debug("Could not read settings.DATABASE_URL: %s", type(e).__name__)
    return None


def _get_database_url_from_env() -> Optional[str]:
    return os.environ.get("DATABASE_URL")


def _get_database_url_from_dotenv() -> Optional[str]:
    env_path = os.path.join(os.getcwd(), ".env")
    if not os.path.exists(env_path):
        return None
    try:
        raw = open(env_path, "rb").read()
        enc = chardet.detect(raw).get("encoding") or "utf-8"
        text = raw.decode(enc, errors="replace")
        for line in text.splitlines():
            if not line or line.strip().startswith("#"):
                continue
            if line.strip().startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception as e:
        logger.warning("Error reading .env: %s", type(e).__name__)
        logger.debug(traceback.format_exc())
    return None


def _get_database_url_safely() -> str:
    # 1
    db_url = _get_database_url_from_settings()
    if db_url:
        logger.debug("DATABASE_URL obtained from settings")
        return db_url

    # 2
    db_url = _get_database_url_from_env()
    if db_url:
        logger.debug("DATABASE_URL obtained from environment")
        return db_url

    # 3
    db_url = _get_database_url_from_dotenv()
    if db_url:
        logger.debug("DATABASE_URL obtained from .env (detected encoding)")
        return db_url

    # 4 fallback (development only)
    fallback = "postgresql://postgres:d1ma385db123@localhost:5432/ragdb"
    logger.warning("Falling back to hardcoded DATABASE_URL (dev only)")
    return fallback


class DatabaseManager:
    def __init__(self):
        self.engine = None
        self.SessionLocal: Optional[sessionmaker] = None
        # store last exception for diagnostics
        self._last_connection_exc: Optional[Exception] = None

    def _dump_db_url_debug_info(self) -> None:
        try:
            # settings
            try:
                val = getattr(settings, "DATABASE_URL", None)
                logger.debug("settings.DATABASE_URL repr: %r", val)
            except Exception as e:
                logger.debug("settings.DATABASE_URL read error: %s", type(e).__name__)
            # env
            env_val = os.environ.get("DATABASE_URL")
            if env_val is not None:
                logger.debug("env DATABASE_URL repr: %r", env_val[:300])
            else:
                logger.debug("env DATABASE_URL: not set")

            # .env bytes & encoding detection
            env_path = os.path.join(os.getcwd(), ".env")
            if os.path.exists(env_path):
                raw = open(env_path, "rb").read()
                enc = chardet.detect(raw).get("encoding") or "utf-8"
                logger.debug(".env detected encoding: %s", enc)
                logger.debug(".env first 400 bytes repr: %r", raw[:400])
            else:
                logger.debug(".env file not present at cwd")
        except Exception:
            logger.debug("Exception while dumping DB URL debug info:\n%s", traceback.format_exc())

    def _setup_engine(self, test_connection: bool = True) -> None:
        database_url = _get_database_url_safely()
        logger.info("Using DATABASE_URL (truncated): %s", (database_url[:80] + "...") if database_url else "None")

        engine_kwargs = {
            "pool_pre_ping": True,
            "future": True,
            "echo": bool(getattr(settings, "SQLALCHEMY_ECHO", False)),
            "pool_size": int(getattr(settings, "POOL_SIZE", 5)),
            "max_overflow": int(getattr(settings, "MAX_OVERFLOW", 10)),
        }

        try:
            self.engine = create_engine(database_url, **engine_kwargs)

            @event.listens_for(self.engine, "connect")
            def _set_client_encoding(dbapi_connection, connection_record):
                try:
                    if hasattr(dbapi_connection, "set_client_encoding"):
                        dbapi_connection.set_client_encoding("UTF8")
                except Exception:
                    logger.debug("Could not set client encoding on DBAPI connection")

            self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False, future=True)

            if test_connection:
                ok = self._test_connection()
                if not ok:
                    # If failure looks like UnicodeDecodeError, try fallbacks once
                    exc = self._last_connection_exc
                    if isinstance(exc, UnicodeDecodeError):
                        logger.warning("Connection test failed with UnicodeDecodeError: attempting fallback DB URL sources")
                        self._dump_db_url_debug_info()

                        # try env then .env explicitly
                        fallback_candidates = [
                            _get_database_url_from_env(),
                            _get_database_url_from_dotenv(),
                        ]
                        tried = set()
                        for candidate in fallback_candidates:
                            if not candidate or candidate in tried:
                                continue
                            tried.add(candidate)
                            logger.info("Retrying engine creation with candidate DB URL (truncated): %s", (candidate[:80] + "..."))
                            try:
                                self.engine.dispose() if self.engine else None
                            except Exception:
                                pass
                            try:
                                self.engine = create_engine(candidate, **engine_kwargs)
                                self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False, future=True)
                                if self._test_connection():
                                    logger.info("Fallback candidate worked; connection established")
                                    return
                            except Exception as e2:
                                logger.warning("Fallback candidate failed: %s", type(e2).__name__)
                                logger.debug(traceback.format_exc())

                        # if all fallbacks failed, raise original reason
                        raise RuntimeError("Database connection test failed (UnicodeDecodeError)")

                    # if not UnicodeDecodeError, raise generic failure
                    raise RuntimeError("Database connection test failed")

            logger.info("Database engine & session factory setup successful")

        except Exception as exc:
            logger.exception("Error setting up database engine: %s", type(exc).__name__)
            # ensure clean state
            self.engine = None
            self.SessionLocal = None
            # keep the last exception for diagnostics
            self._last_connection_exc = exc
            raise

    def _test_connection(self) -> bool:
        if not self.engine:
            logger.debug("No engine available for test_connection")
            return False
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.debug("Database connection test successful")
            self._last_connection_exc = None
            return True
        except Exception as exc:
            # record the actual exception (UnicodeDecodeError or others)
            self._last_connection_exc = exc
            logger.warning("Database connection test failed: %s", type(exc).__name__)
            # log full traceback at debug level for local inspection
            logger.debug(traceback.format_exc())
            return False

    def ensure_connection(self) -> None:
        if self.engine is None or not self._test_connection():
            logger.info("Engine missing or unreachable; attempting to recreate engine with test_connection=True")
            self._setup_engine(test_connection=True)

    def create_tables(self) -> None:
        try:
            self.ensure_connection()

            if self.engine is None:
                raise RuntimeError("Engine not initialized; cannot create tables")

            # Import models to ensure they are registered with Base.metadata
            try:
                import models.user  # noqa: F401
                import models.conversation  # noqa: F401
                import models.document  # noqa: F401
                import models.message  # noqa: F401
                logger.debug("Model modules imported for metadata registration")
            except Exception as imp_exc:
                logger.warning("Some model modules could not be imported: %s", type(imp_exc).__name__)
                logger.debug(traceback.format_exc())

            Base.metadata.create_all(bind=self.engine)
            logger.info("Tables créées / vérifiées avec succès")

        except Exception as exc:
            logger.exception("Erreur lors de la création des tables: %s", type(exc).__name__)
            msg = str(exc)
            if "codec can't decode" in msg or isinstance(exc, UnicodeDecodeError) or isinstance(self._last_connection_exc, UnicodeDecodeError):
                logger.error("Possible encoding issue detected. Vérifiez l'encodage de vos fichiers de config et la locale PostgreSQL.")
                logger.info("Suggestion: ALTER DATABASE ragdb SET client_encoding TO 'UTF8';")
            raise

    def drop_tables(self) -> None:
        debug_mode = bool(getattr(settings, "DEBUG", False))
        if not debug_mode:
            raise RuntimeError("La suppression des tables n'est autorisée qu'en mode DEBUG")

        if self.engine is None:
            self._setup_engine(test_connection=False)

        try:
            Base.metadata.drop_all(bind=self.engine)
            logger.warning("Toutes les tables ont été supprimées (dev only)")
        except Exception as exc:
            logger.exception("Erreur lors de la suppression des tables: %s", type(exc).__name__)
            raise

    def get_session(self) -> Session:
        if self.SessionLocal is None:
            self._setup_engine(test_connection=False)
        if self.SessionLocal is None:
            raise RuntimeError("Session factory not initialized")
        return self.SessionLocal()

    def close(self) -> None:
        if self.engine:
            try:
                self.engine.dispose()
                logger.info("Connexions de base de données fermées")
            except Exception as exc:
                logger.debug("Error while disposing engine: %s", type(exc).__name__)


# module-level instance (used by your app)
db_manager = DatabaseManager()


# FastAPI-friendly generator dependency
def get_db() -> Generator[Session, None, None]:
    db = db_manager.get_session()
    try:
        yield db
    except Exception as exc:
        logger.exception("Erreur de session DB: %s", type(exc).__name__)
        db.rollback()
        raise
    finally:
        db.close()


# Context manager wrapper
@contextmanager
def get_db_context():
    db = db_manager.get_session()
    try:
        yield db
        db.commit()
    except Exception as exc:
        logger.exception("Erreur dans le contexte DB: %s", type(exc).__name__)
        db.rollback()
        raise
    finally:
        db.close()


class AlembicConfig:
    @staticmethod
    def get_config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", "alembic")
        cfg.set_main_option("sqlalchemy.url", _get_database_url_safely())
        return cfg

    @staticmethod
    def create_migration(message: str) -> None:
        try:
            from alembic import command
            config = AlembicConfig.get_config()
            command.revision(config, autogenerate=True, message=message)
            logger.info("Migration créée: %s", message)
        except Exception as exc:
            logger.exception("Erreur lors de la création de la migration: %s", type(exc).__name__)
            raise

    @staticmethod
    def run_migrations() -> None:
        try:
            from alembic import command
            config = AlembicConfig.get_config()
            command.upgrade(config, "head")
            logger.info("Migrations exécutées avec succès")
        except Exception as exc:
            logger.exception("Erreur lors de l'exécution des migrations: %s", type(exc).__name__)
            raise

    @staticmethod
    def rollback_migration(revision: str = "-1") -> None:
        try:
            from alembic import command
            config = AlembicConfig.get_config()
            command.downgrade(config, revision)
            logger.info("Migration annulée: %s", revision)
        except Exception as exc:
            logger.exception("Erreur lors de l'annulation de la migration: %s", type(exc).__name__)
            raise


def init_db() -> None:
    logger.info("🔄 Initializing database...")
    db_manager.create_tables()
    logger.info("Base de données initialisée avec succès")


def close_db() -> None:
    db_manager.close()


__all__ = [
    "Base",
    "db_manager",
    "get_db",
    "get_db_context",
    "init_db",
    "close_db",
    "AlembicConfig",
]
