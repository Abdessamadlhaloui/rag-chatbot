
from typing import List, Optional, Dict, Any
from datetime import datetime
from sqlalchemy.orm import Session
from sqlalchemy import desc, and_
import json
import logging
from uuid import uuid4

from models.conversation import Conversation
from models.message import Message, MessageRole
from schemas.chat import ChatRequest, ChatResponse
from services.rag_service import RAGService

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, Any] = {}
        self.user_sessions: Dict[int, str] = {}

    async def connect(self, websocket, user_id: int) -> str:
        await websocket.accept()
        session_id = str(uuid4())
        self.active_connections[session_id] = websocket
        self.user_sessions[user_id] = session_id
        logger.info(f"User {user_id} connected with session {session_id}")
        return session_id

    def disconnect(self, session_id: str, user_id: int):
        if session_id in self.active_connections:
            del self.active_connections[session_id]
        if user_id in self.user_sessions:
            del self.user_sessions[user_id]
        logger.info(f"User {user_id} disconnected from session {session_id}")

    async def send_personal_message(self, message: str, session_id: str):
        if session_id in self.active_connections:
            websocket = self.active_connections[session_id]
            await websocket.send_text(message)

    async def send_typing_indicator(self, session_id: str, is_typing: bool):
        if session_id in self.active_connections:
            message = {
                "type": "typing",
                "is_typing": is_typing,
                "timestamp": datetime.utcnow().isoformat()
            }
            await self.send_personal_message(json.dumps(message), session_id)


class ChatService:
    def __init__(self, db: Session, rag_service: RAGService = None):
        self.db = db
        self.rag_service = rag_service
        self.connection_manager = ConnectionManager()

    def create_conversation(self, user_id: int, title: str = None) -> Conversation:
        try:
            conversation = Conversation(
                user_id=user_id,
                title=title or f"Conversation {datetime.utcnow().strftime('%Y-%m-%d %H:%M')}",
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            self.db.add(conversation)
            self.db.commit()
            self.db.refresh(conversation)
            logger.info(f"Created conversation {conversation.id} for user {user_id}")
            return conversation
        except Exception as e:
            logger.exception(f"Error creating conversation: {str(e)}")
            self.db.rollback()
            raise

    def get_conversation(self, conversation_id: int, user_id: int) -> Optional[Conversation]:
        try:
            return self.db.query(Conversation).filter(
                and_(
                    Conversation.id == conversation_id,
                    Conversation.user_id == user_id
                )
            ).first()
        except Exception as e:
            logger.exception(f"Error getting conversation {conversation_id}: {str(e)}")
            return None

    def get_user_conversations(self, user_id: int, skip: int = 0, limit: int = 20) -> List[Conversation]:
        try:
            return self.db.query(Conversation).filter(
                Conversation.user_id == user_id
            ).order_by(desc(Conversation.updated_at)).offset(skip).limit(limit).all()
        except Exception as e:
            logger.exception(f"Error getting user conversations: {str(e)}")
            return []

    def add_message(self, conversation_id: int, user_id: int, content: str, role: MessageRole, metadata: Dict[str, Any] = None) -> Message:
        try:
            if content:
                import re
                import unicodedata
                content = re.sub(r'[\ud800-\udfff]', '', content)
                content = unicodedata.normalize('NFKD', content)
                content = content.encode('utf-8', errors='ignore').decode('utf-8')

            message = Message(
                conversation_id=conversation_id,
                user_id=user_id,
                content=content,
                role=role,
                metadata=metadata or {}
            )
            self.db.add(message)

            conversation = self.db.query(Conversation).filter(Conversation.id == conversation_id).first()
            if conversation:
                conversation.updated_at = datetime.utcnow()
                # If Conversation has helper methods, they will run
                try:
                    conversation.update_message_count()
                    conversation.update_last_message_timestamp()
                except Exception:
                    pass

            self.db.commit()
            self.db.refresh(message)
            logger.info(f"Added {role} message to conversation {conversation_id}")
            return message
        except Exception as e:
            logger.exception(f"Error adding message: {str(e)}")
            self.db.rollback()
            raise

    def get_conversation_messages(self, conversation_id: int, skip: int = 0, limit: int = 50) -> List[Message]:
        try:
            return self.db.query(Message).filter(
                Message.conversation_id == conversation_id
            ).order_by(Message.created_at).offset(skip).limit(limit).all()
        except Exception as e:
            logger.exception(f"Error getting conversation messages: {str(e)}")
            return []

    def get_conversation_history(self, conversation_id: int, limit: int = 10) -> List[Dict[str, str]]:
        try:
            messages = self.db.query(Message).filter(
                Message.conversation_id == conversation_id
            ).order_by(desc(Message.created_at)).limit(limit).all()
            messages.reverse()
            history = []
            for msg in messages:
                history.append({
                    "role": msg.role,
                    "content": msg.content or "",
                    "timestamp": msg.created_at.isoformat()
                })
            return history
        except Exception as e:
            logger.exception(f"Error getting conversation history: {str(e)}")
            return []

    async def process_message(self, user_id: int, message_request: ChatRequest) -> ChatResponse:
        try:
            if not message_request.message or not message_request.message.strip():
                raise ValueError("Message content cannot be empty")

            conversation = None
            if message_request.conversation_id:
                conversation = self.get_conversation(message_request.conversation_id, user_id)

            if not conversation:
                conversation = self.create_conversation(user_id)

            user_message = self.add_message(conversation.id, user_id, message_request.message, MessageRole.USER)

            if self.rag_service:
                try:
                    history = self.get_conversation_history(conversation.id)
                    rag_response = await self.rag_service.generate_response(
                        query=message_request.message,
                        conversation_history=history,
                        user_id=user_id,
                        conversation_id=conversation.id
                    )

                    if not rag_response or not isinstance(rag_response, dict):
                        raise ValueError("Invalid RAG response format")

                    response_text = rag_response.get("response", "").strip()
                    if not response_text:
                        raise ValueError("Empty response from RAG service")

                    test_responses = [
                        "Je suis desole, le service RAG n'est pas disponible",
                        "I'm sorry, I cannot process your request",
                        "Service temporarily unavailable",
                        "Error generating response"
                    ]

                    is_test_response = any(test_phrase.lower() in response_text.lower() for test_phrase in test_responses)

                    if is_test_response:
                        logger.warning(f"RAG service returned test/fallback response: {response_text}")
                        raise ValueError("RAG service returned fallback response")

                    assistant_message = self.add_message(
                        conversation.id,
                        user_id,
                        response_text,
                        MessageRole.ASSISTANT,
                        {
                            "sources": rag_response.get("sources", []),
                            "confidence": rag_response.get("confidence", 0.0),
                            "rag_status": "success"
                        }
                    )

                    return ChatResponse(
                        message=response_text,
                        conversation_id=conversation.id,
                        message_id=assistant_message.id,
                        sources=rag_response.get("sources", []),
                        confidence=rag_response.get("confidence", 0.0),
                        timestamp=assistant_message.created_at
                    )

                except Exception as rag_error:
                    logger.exception(f"RAG service error: {str(rag_error)}")

            fallback_message = "Je suis désolé, je rencontre actuellement des difficultés techniques. Veuillez réessayer dans quelques instants."

            assistant_message = self.add_message(
                conversation.id,
                user_id,
                fallback_message,
                MessageRole.ASSISTANT,
                {"rag_status": "fallback", "error": "RAG service unavailable"}
            )

            return ChatResponse(
                message=fallback_message,
                conversation_id=conversation.id,
                message_id=assistant_message.id,
                sources=[],
                confidence=0.0,
                timestamp=assistant_message.created_at
            )

        except Exception as e:
            logger.exception(f"Error processing message: {str(e)}")
            try:
                self.db.rollback()
            except Exception:
                pass

            error_message = "Une erreur inattendue s'est produite. Veuillez réessayer."

            try:
                if 'conversation' not in locals() or not conversation:
                    conversation = self.create_conversation(user_id)

                error_assistant_message = self.add_message(
                    conversation.id,
                    user_id,
                    error_message,
                    MessageRole.ASSISTANT,
                    {"rag_status": "error", "error": str(e)}
                )

                return ChatResponse(
                    message=error_message,
                    conversation_id=conversation.id,
                    message_id=error_assistant_message.id,
                    sources=[],
                    confidence=0.0,
                    timestamp=error_assistant_message.created_at
                )
            except Exception:
                raise


    async  def get_or_create_conversation(self, user_id: int, conversation_id: Optional[int] = None, title: Optional[str] = None) -> Conversation:
        """
        Return an existing conversation or create a new one.

        Behavior:
        - If conversation_id is provided: try to fetch that conversation for the user and return it.
        - If conversation_id is None: return the most recently updated conversation for the user, if any.
        - If no conversation is found: create a new conversation (title optional) and return it.
        """
        try:
            # If an id was provided, try to fetch that conversation for the user
            if conversation_id:
                conv = self.get_conversation(conversation_id, user_id)
                if conv:
                    logger.info(f"Found existing conversation {conv.id} for user {user_id}")
                    return conv
                else:
                    logger.info(f"Conversation id {conversation_id} not found for user {user_id} - will create or fallback to latest")

            # No id provided (or the id was not found) -> try to return the most recently updated conversation for this user
            conv = self.db.query(Conversation).filter(Conversation.user_id == user_id).order_by(desc(Conversation.updated_at)).first()
            if conv:
                logger.info(f"Returning latest conversation {conv.id} for user {user_id}")
                return conv

            # Nothing found -> create a new conversation
            logger.info(f"No existing conversation for user {user_id}. Creating a new one.")
            return self.create_conversation(user_id, title=title)

        except Exception as e:
            logger.exception(f"Error in get_or_create_conversation for user {user_id}: {str(e)}")
            # As a best-effort fallback, attempt to create a new conversation.
            try:
                return self.create_conversation(user_id, title=title)
            except Exception as create_err:
                # If creation also fails, re-raise the original exception to surface the issue.
                logger.exception(f"Failed to create conversation in fallback: {str(create_err)}")
                raise


    # Other helper methods remain unchanged (delete_conversation, update_conversation_title, etc.)


connection_manager = ConnectionManager()
