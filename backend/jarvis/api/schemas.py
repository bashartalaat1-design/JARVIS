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


class VisionAnalyzeRequest(BaseModel):
    image_base64: str = Field(min_length=100, max_length=7_000_000)
    question: str = Field(default="Describe the visible desktop and identify the main application and important interface elements.", max_length=500)


class ScreenControlBounds(BaseModel):
    left: int
    top: int
    right: int
    bottom: int


class ScreenClickPreviewRequest(BaseModel):
    window_handle: int = Field(ge=1)
    process_id: int = Field(ge=1)
    control_type: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=160)
    automation_id: str = Field(min_length=1, max_length=100)
    bounds: ScreenControlBounds


class ScreenClickExecuteRequest(BaseModel):
    preview_id: str = Field(min_length=30, max_length=100)
    confirmed: bool = False


class ScreenClickCancelRequest(BaseModel):
    preview_id: str = Field(min_length=30, max_length=100)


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


class TerminalPreviewRequest(BaseModel):
    action: str = Field(min_length=1, max_length=64)


class TerminalExecuteRequest(BaseModel):
    preview_id: str = Field(min_length=20, max_length=100)
    confirmed: bool = False


class TerminalCancelRequest(BaseModel):
    preview_id: str = Field(min_length=20, max_length=100)


class AppOpenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class AppConfirmRequest(BaseModel):
    preview_id: str = Field(min_length=20, max_length=100)
    confirmed: bool = False


class AppCancelRequest(BaseModel):
    preview_id: str = Field(min_length=20, max_length=100)


class WhatsAppOpenChatRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WhatsAppSendPreviewRequest(BaseModel):
    chat: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=2000)


class WhatsAppSendConfirmRequest(BaseModel):
    token: str = Field(min_length=20, max_length=100)
    confirmed: bool = False
