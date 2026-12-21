from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(
        default="default",
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )


class TaskPlanRequest(BaseModel):
    objective: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(
        default="default",
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=8, ge=1, le=10)


class WebReadRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class WebResearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    conversation_id: str = Field(
        default="default",
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    source_limit: int = Field(default=3, ge=1, le=3)


class VoiceRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class FileSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=30, ge=1, le=100)


class TerminalRequest(BaseModel):
    action: str
    approved: bool = False
