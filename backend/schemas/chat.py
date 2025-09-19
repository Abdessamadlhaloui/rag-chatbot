# backend/schemas/chat.py
from pydantic import BaseModel, Field, validator
from typing import List, Optional, Dict, Any
from datetime import datetime
from enum import Enum


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)
    role: MessageRole = MessageRole.USER
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @validator("content")
    def validate_content(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Le contenu du message ne peut pas être vide")
        return v.strip()


class MessageResponse(BaseModel):
    id: int
    conversation_id: int
    user_id: int
    content: str
    role: MessageRole
    created_at: datetime
    confidence_score: Optional[float] = None
    sources: List[Dict[str, Any]] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    token_count: Optional[int] = None
    has_sources: bool = False
    source_count: int = 0

    class Config:
        from_attributes = True


class ChatRequest(BaseModel):
    """
    Requête principale pour envoyer un message au endpoint de chat.
    Accepte à la fois `conversationHistory` (camelCase) et `conversation_history` (snake_case).
    """
    message: str = Field(..., min_length=1, max_length=2000, description="The chat message content")
    # identifiant de conversation existante (optionnel)
    conversation_id: Optional[int] = Field(None, description="ID of existing conversation, if any")
    # supporte le payload envoyé par le frontend sous forme de conversationHistory (camelCase)
    conversation_history: List[MessageCreate] = Field(default_factory=list, alias="conversationHistory")
    # contexte additionnel (ex: user locale, metadata)
    context: Dict[str, Any] = Field(default_factory=dict, description="Additional context for the message")
    # optionnel: quel modèle utiliser
    model: Optional[str] = None

    @validator("message")
    def validate_message(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Le message ne peut pas être vide")
        return v.strip()

    @validator("conversation_id")
    def validate_conversation_id(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v <= 0:
            raise ValueError("L'ID de conversation doit être positif")
        return v

    class Config:
        # Pydantic v2: allow_population_by_field_name renamed to populate_by_name
        populate_by_name = True
        json_schema_extra = {
            "example": {
                "message": "Bonjour, peux-tu m'aider à trouver un article ?",
                "conversation_id": None,
                "conversationHistory": [
                    {"content": "Bonjour", "role": "user", "metadata": {}},
                    {"content": "Bonjour ! Comment puis-je vous aider ?", "role": "assistant", "metadata": {}}
                ],
                "context": {"locale": "fr"},
                "model": None
            }
        }


class ChatResponse(BaseModel):
    message: str
    conversation_id: int
    message_id: int
    sources: List[Dict[str, Any]] = Field(default_factory=list)
    confidence: Optional[float] = None
    timestamp: datetime
    processing_time: Optional[float] = None

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "message": "Bonjour ! Voici ce que j'ai trouvé...",
                "conversation_id": 1,
                "message_id": 123,
                "sources": [],
                "confidence": 0.95,
                "timestamp": "2023-01-01T00:00:00",
                "processing_time": 1.5
            }
        }


class ConversationCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=255)

    @validator("title")
    def validate_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if not v.strip():
            return None
        return v.strip()


class ConversationUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=255)
    is_active: Optional[bool] = None
    tags: List[str] = Field(default_factory=list)


class ConversationResponse(BaseModel):
    id: int
    user_id: int
    title: str
    created_at: datetime
    updated_at: datetime
    last_message_at: Optional[datetime] = None
    is_active: bool = True
    message_count: int = 0
    summary: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    duration_minutes: Optional[float] = None
    is_recent: bool = False

    class Config:
        from_attributes = True


class ConversationListResponse(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int = 0
    last_message: Optional[str] = None
    last_message_at: Optional[datetime] = None
    is_recent: bool = False

    class Config:
        from_attributes = True


class ChatHistoryRequest(BaseModel):
    conversation_id: int
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    include_sources: bool = False


class ChatHistoryResponse(BaseModel):
    conversation_id: int
    messages: List[MessageResponse]
    total_messages: int
    has_more: bool

    class Config:
        from_attributes = True


class ChatStreamChunk(BaseModel):
    chunk: str
    conversation_id: int
    is_complete: bool = False
    message_id: Optional[int] = None
    sources: List[Dict[str, Any]] = Field(default_factory=list)


class ChatWebSocketMessage(BaseModel):
    # Pydantic v2: use `pattern` instead of `regex`
    type: str = Field(..., pattern="^(chat_message|ping|join_room|leave_room)$")
    message: Optional[str] = None
    conversation_id: Optional[int] = None
    user_id: Optional[int] = None
    timestamp: Optional[datetime] = None


class ChatWebSocketResponse(BaseModel):
    type: str
    data: Dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class ChatStatsResponse(BaseModel):
    total_conversations: int = 0
    active_conversations: int = 0
    total_messages: int = 0
    messages_today: int = 0
    average_messages_per_conversation: float = 0.0
    most_active_users: List[Dict[str, Any]] = Field(default_factory=list)
    conversation_trends: Dict[str, int] = Field(default_factory=dict)

    class Config:
        from_attributes = True
