from functools import lru_cache
from os import getenv, replace
from pathlib import Path
from re import fullmatch
from sys import platform
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


def default_data_dir() -> Path:
    legacy = ROOT / "data"
    if (legacy / "mindmap.db").is_file():
        return legacy
    if platform == "win32":
        base = Path(getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "mindmap-agent"


def custom_key(directory: Path) -> str:
    path = directory / ".env"
    if not path.exists():
        return ""
    return dotenv_values(path, interpolate=False).get("DEEPSEEK_API_KEY") or ""


def save_custom_key(directory: Path, value: str) -> None:
    if not fullmatch(r"[A-Za-z0-9_-]{12,256}", value):
        raise ValueError("请输入有效格式的 DeepSeek API Key")
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, prefix=".env.", delete=False) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(f"DEEPSEEK_API_KEY={value}\n")
            temp.close()
            replace(temporary, directory / ".env")
        finally:
            temp.close()
            temporary.unlink(missing_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    deepseek_api_key: SecretStr = SecretStr("")
    mindmap_data_dir: Path = Field(default_factory=default_data_dir)
    mindmap_account_origin: str = ""
    mindmap_accounts_required: bool = False
    mindmap_budget_yuan: float = Field(10, gt=0, le=10)
    tesseract_cmd: str = "tesseract"
    tesseract_lang: str = "chi_sim+eng"
    tessdata_dir: Path | None = None
    libreoffice_cmd: str = "soffice"
    onlyoffice_jwt_secret: SecretStr = SecretStr("")
    onlyoffice_account_playback: bool = False
    onlyoffice_public_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:8081")
    onlyoffice_storage_url: AnyHttpUrl = AnyHttpUrl("http://web")

    max_files: int = 10
    max_file_bytes: int = 25 * 1024 * 1024
    max_batch_bytes: int = 80 * 1024 * 1024
    max_document_units: int = 2000
    max_pages: int = 200
    max_document_chars: int = 240_000

    @field_validator("mindmap_account_origin")
    @classmethod
    def validate_account_origin(cls, value: str) -> str:
        origin = value.strip().rstrip("/")
        if not origin:
            return ""
        url = urlsplit(origin)
        loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not url.hostname or url.username is not None or url.path or url.query or url.fragment
                or not (url.scheme == "https" or (url.scheme == "http" and loopback))):
            raise ValueError("请设置完整的 HTTPS 站点来源，例如 https://mindmap.example.com")
        return origin


@lru_cache
def settings() -> Settings:
    return Settings()

