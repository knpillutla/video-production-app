import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PerformerType = Literal["solo", "duo", "band", "ensemble", "choir", "orchestra"]
MemberGender = Literal["unspecified", "female", "male", "non_binary"]
PerformanceMode = Literal["vocal", "instrumental", "both", "character"]


class MemberInput(BaseModel):
    name: str = Field(default="", max_length=160)
    role: str = Field(default="performer", max_length=100)
    gender: MemberGender = "unspecified"
    age: int | None = Field(default=None, ge=18, le=90)
    performance_mode: PerformanceMode = "vocal"
    instruments: list[str] = Field(default_factory=list, max_length=30)


class PerformerInput(BaseModel):
    name: str = Field(default="", max_length=160)
    creative_instructions: str = Field(default="", max_length=8000)
    performer_type: PerformerType = "solo"
    culture: str = Field(default="", max_length=100)
    region: str = Field(default="", max_length=100)
    country: str = Field(default="", max_length=100)
    ethnicity: str = Field(default="", max_length=100)
    languages: list[str] = Field(default_factory=lambda: ["te"], min_length=1, max_length=30)
    members: list[MemberInput] = Field(default_factory=list, max_length=200)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        return value.strip()

    @field_validator("languages")
    @classmethod
    def language_codes(cls, values):
        if any(
            not re.fullmatch(r"(?:[A-Za-z]{2,8}|x)(?:-[A-Za-z0-9]{1,8})*", v) or len(v) > 63 for v in values
        ):
            raise ValueError("Select a language or use a language tag such as es, sw, zh-Hant or es-419")
        return list(dict.fromkeys(v.lower() for v in values))

    @model_validator(mode="after")
    def valid_members(self):
        if self.performer_type == "solo" and len(self.members) > 1:
            raise ValueError("Solo performers support one member")
        if self.performer_type == "duo" and len(self.members) not in (0, 2):
            raise ValueError("A duo requires two members")
        return self


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MemberView(MemberInput, Record):
    id: UUID


class PerformerView(Record):
    id: UUID
    name: str
    performer_type: str
    culture: str
    region: str
    country: str = ""
    ethnicity: str = ""
    languages: list[str]
    status: str
    created_at: datetime
    preview_url: str | None = None
    members: list[MemberView] = Field(default_factory=list)


class AssetView(Record):
    id: UUID
    logical_key: str
    checksum: str
    size: int
    media_type: str
    source: str
    created_at: datetime


class JobInput(BaseModel):
    kind: Literal["storage_verify"] = "storage_verify"
    queue: Literal["generation", "render", "publishing", "analytics"] = "generation"


class JobView(Record):
    id: UUID
    kind: str
    queue: str
    status: str
    attempts: int
    result: dict
    error: str | None
    created_at: datetime
    updated_at: datetime
