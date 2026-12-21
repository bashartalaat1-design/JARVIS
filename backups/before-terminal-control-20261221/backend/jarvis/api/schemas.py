from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(default="default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class TaskPlanRequest(BaseModel):
    objective: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(default="default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=8, ge=1, le=10)


class WebReadRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class WebResearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    conversation_id: str = Field(default="default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    source_limit: int = Field(default=3, ge=1, le=3)


class VoiceRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class FileSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=30, ge=1, le=100)


class FileRootRequest(BaseModel):
    path: str = Field(min_length=3, max_length=500)


class FileSearchIntelRequest(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    root_id: str | None = Field(default=None, min_length=12, max_length=12)
    limit: int = Field(default=30, ge=1, le=100)


class FileReadRequest(BaseModel):
    root_id: str = Field(min_length=12, max_length=12)
    relative_path: str = Field(min_length=1, max_length=1000)


class FileBrowseRequest(BaseModel):
    root_id: str = Field(min_length=12, max_length=12)
    relative_path: str = Field(default="", max_length=1000)


class FileAnalyzeRequest(BaseModel):
    root_id: str = Field(min_length=12, max_length=12)
    relative_path: str = Field(min_length=1, max_length=1000)


class TerminalRequest(BaseModel):
    action: str
    approved: bool = False
