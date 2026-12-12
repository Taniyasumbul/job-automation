"""User-supplied application and search preferences."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .resume_parser import DATA_DIR


class ApplicationContact(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(default="", max_length=100)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(min_length=7, max_length=40)
    current_location: str = Field(default="", max_length=140)
    linkedin: str = Field(default="", max_length=400)
    github: str = Field(default="", max_length=400)
    portfolio: str = Field(default="", max_length=400)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid application email.")
        return value

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value):
        if not re.fullmatch(r"[+\d() .-]+", value) or not 7 <= len(re.findall(r"[0-9]", value)) <= 15:
            raise ValueError("Enter a valid application phone number, including its country code.")
        return value


class ApplicationDetails(BaseModel):
    contact: ApplicationContact
    work_authorization: str = Field(default="", max_length=200)
    sponsorship_required: bool | None = None
    earliest_start_date: str = Field(default="", max_length=10)

    @field_validator("earliest_start_date")
    @classmethod
    def valid_start_date(cls, value):
        if value:
            date.fromisoformat(value)
        return value


class Settings(BaseModel):
    preferred_locations: list[str] = []
    open_to_remote: bool | None = None
    work_authorization: str = ""
    sponsorship_required: bool | None = None
    earliest_start_date: str = ""
    compensation: str = ""
    match_threshold: int = Field(default=45, ge=0, le=100)
    application_contact: ApplicationContact | None = None
    application_resume_sha256: str = ""


def settings_path() -> Path:
    return Path(os.environ.get("JOBBOT_SETTINGS_PATH", DATA_DIR / "config.json"))


def load_settings() -> Settings:
    path = settings_path()
    return Settings.model_validate_json(path.read_text()) if path.exists() else Settings()


def save_settings(settings: Settings):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        output.write(settings.model_dump_json(indent=2) + "\n")
    temporary.replace(path)


def contact_signature(settings: Settings, resume_sha256: str) -> str:
    if not settings.application_contact or settings.application_resume_sha256 != resume_sha256:
        return ""
    data = ApplicationDetails(contact=settings.application_contact, work_authorization=settings.work_authorization,
                              sponsorship_required=settings.sponsorship_required, earliest_start_date=settings.earliest_start_date)
    encoded = json.dumps(data.model_dump(), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def require_application_settings() -> Settings:
    from .resume_parser import ensure_current_profile

    settings = load_settings()
    if not contact_signature(settings, ensure_current_profile().resume_sha256):
        raise ValueError("Confirm your application email, name, and phone in Automation before applying.")
    return settings
