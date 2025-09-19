import os
import json
import logging
import base64
import asyncio
from typing import Dict, List, Any, Optional
from contextlib import asynccontextmanager
from datetime import datetime

os.environ['TF_USE_LEGACY_KERAS'] = '1'
os.environ['KERAS_BACKEND'] = 'tensorflow'

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request 
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
import uvicorn

from core.config import settings
from core.database import init_db, close_db
from api.v1.api import api_router
from utils.logging import setup_logging

from services.embedding_service import EmbeddingService
from services.rag_service import RAGService
from services.chat_service import ChatService

setup_logging()
logger = logging.getLogger(__name__)

def _sanitize_for_json(obj: Any):
    """
    Replace raw bytes by a short base64 prefix representation.
    """
    try:
        if isinstance(obj, bytes):
            prefix = base64.b64encode(obj[:512]).decode(errors="ignore")
            return {"__bytes_base64_prefix__": prefix, "truncated": True}
        if isinstance(obj, dict):
            return {k: _sanitize_for_json(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_sanitize_for_json(v) for v in obj]
        return obj
    except Exception as e:
        logger.debug("Sanitize error: %s", e)
        return str(obj)

class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.user_connections: Dict[str, List[str]] = {}

    async def connect(self, websocket: WebSocket, connection_id: str, user_id: Optional[str] = None):
        await websocket.accept()
        self.active_connections[connection_id] = websocket

        if user_id:
            self.user_connections.setdefault(user_id, [])
            if connection_id not in self.user_connections[user_id]:
                self.user_connections[user_id].append(connection_id)

        logger.info("WebSocket connection established: %s", connection_id)

    def disconnect(self, connection_id: str, user_id: Optional[str] = None):
        self.active_connections.pop(connection_id, None)

        if user_id and user_id in self.user_connections:
            if connection_id in self.user_connections[user_id]:
                self.user_connections[user_id].remove(connection_id)
            if not self.user_connections[user_id]:
                del self.user_connections[user_id]

        logger.info("WebSocket connection closed: %s", connection_id)

    async def send_personal_message(self, message: dict, connection_id: str):
        ws = self.active_connections.get(connection_id)
        if not ws:
            logger.debug("No active websocket for connection_id=%s", connection_id)
            return
        try:
            await ws.send_text(json.dumps(message, default=str))
        except Exception as e:
            logger.error("Error sending message to %s: %s", connection_id, e)
            # best-effort disconnect
            try:
                self.disconnect(connection_id)
            except Exception:
                logger.debug("Disconnect failed for %s", connection_id)

    async def send_to_user(self, message: dict, user_id: str):
        for cid in list(self.user_connections.get(user_id, [])):
            await self.send_personal_message(message, cid)

    async def broadcast(self, message: dict):
        for cid in list(self.active_connections.keys()):
            await self.send_personal_message(message, cid)

manager = ConnectionManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Initialize DB and long-lived services here, and ensure cleanup.
    Keeps embedding_service and rag_service as singletons in app.state.
    Adds a concurrency semaphore to protect the RAG/LLM pipeline.
    """
    logger.info("🚀 Starting RAG Chatbot Application...")

    # Initialize DB first (synchronous in your codebase)
    try:
        logger.info("📊 Initializing database...")
        init_db()
        logger.info("Database initialized")
    except Exception as e_db:
        logger.exception("Database initialization failed: %s", e_db)
        raise

    embedding_service: Optional[EmbeddingService] = None
    rag_service: Optional[RAGService] = None

    # concurrency controls
    rag_semaphore = asyncio.Semaphore(getattr(settings, "RAG_MAX_CONCURRENCY", 4))
    startup_timeout = getattr(settings, "STARTUP_TIMEOUT_SECONDS", 120)

    try:
        # Initialize EmbeddingService
        embedding_service = EmbeddingService()
        try:
            logger.info("🔄 Initializing EmbeddingService (timeout=%s)s", startup_timeout)
            await asyncio.wait_for(embedding_service.initialize(), timeout=startup_timeout)
            logger.info("EmbeddingService initialized")
        except Exception as e:
            logger.exception("EmbeddingService failed to initialize: %s", e)
            raise

        # Initialize RAGService (may pull models; watch timeout)
        rag_service = RAGService(embedding_service)
        try:
            logger.info("🔄 Initializing RAGService (timeout=%s)s", startup_timeout)
            await asyncio.wait_for(rag_service.initialize(), timeout=startup_timeout)
            logger.info("RAGService initialized")
        except Exception as e:
            # If RAG fails to init, keep serving (embedding-based endpoints & health will show degraded)
            logger.warning("RAGService initialization failed: %s", e)
            # do not re-raise: allow app to start but mark rag not ready
            rag_service = rag_service  # keep instance; rag_service._model_ready may be False

        # Attach services & semaphores to app.state for reuse
        app.state.embedding_service = embedding_service
        app.state.rag_service = rag_service
        app.state.rag_semaphore = rag_semaphore
        app.state.connection_manager = manager

        logger.info("✅ Application started successfully!")
        yield

    finally:
        logger.info("🔄 Lifespan cleanup starting...")

        # Close active websockets (ask them to close politely)
        for connection_id, ws in list(manager.active_connections.items()):
            try:
                await ws.close()
            except Exception as e:
                logger.warning("Error closing websocket %s: %s", connection_id, e)

        # Cleanup RAGService
        try:
            if rag_service and hasattr(rag_service, "cleanup"):
                cleanup_ret = rag_service.cleanup()
                if hasattr(cleanup_ret, "__await__"):
                    await cleanup_ret
                logger.info("RAGService cleaned up")
        except Exception as e:
            logger.warning("Error cleaning RAGService: %s", e)

        # Cleanup EmbeddingService
        try:
            if embedding_service:
                await embedding_service.cleanup()
                logger.info("EmbeddingService cleaned up")
        except Exception as e:
            logger.warning("Error cleaning EmbeddingService: %s", e)

        # Close DB
        try:
            close_db()
            logger.info("Database closed")
        except Exception as e:
            logger.warning("Error closing DB: %s", e)

        logger.info("✅ Application shutdown completed!")


app = FastAPI(
    title=settings.APP_NAME,
    description=settings.APP_DESCRIPTION,
    version=settings.APP_VERSION,
    openapi_url="/api/v1/openapi.json",
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    lifespan=lifespan
)

def setup_middlewares(app: FastAPI):
    if settings.is_production:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=["*.yourdomain.com", "yourdomain.com"]  # Update to your domain
        )

    app.add_middleware(GZipMiddleware, minimum_size=1000)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS or ["*"],
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=settings.CORS_ALLOW_METHODS or ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=settings.CORS_ALLOW_HEADERS or ["*"],
        expose_headers=["*"],
    )

setup_middlewares(app)

if not settings.is_production:
    try:
        app.mount("/static", StaticFiles(directory="uploads/data"), name="static")
    except Exception as e:
        logger.warning("Could not mount static files directory: %s", e)


app.include_router(api_router, prefix="/api/v1")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    try:
        body_bytes = await request.body()
        if body_bytes:
            try:
                parsed = json.loads(body_bytes.decode("utf-8", errors="replace"))
                safe_body = _sanitize_for_json(parsed)
            except Exception:
                safe_body = {"raw_text": body_bytes.decode("utf-8", "replace")[:2000]}
        else:
            safe_body = None
        safe_errors = _sanitize_for_json(exc.errors())
        content = {"detail": safe_errors, "received_body": safe_body}
        return JSONResponse(status_code=422, content=jsonable_encoder(content))
    except Exception as e:
        logger.exception("Error in validation exception handler: %s", e)
        return JSONResponse(status_code=422, content={"detail": "Validation error (could not render details)"})

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Global exception for %s: %s", request.url.path, exc, exc_info=True)
    if settings.is_production:
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})
    return JSONResponse(status_code=500, content={"detail": "Internal server error", "error": str(exc), "type": type(exc).__name__})


@app.websocket("/ws/chat/{connection_id}")
async def websocket_chat_endpoint(websocket: WebSocket, connection_id: str):
    """
    WebSocket based realtime chat.
    The handler uses a semaphore (app.state.rag_semaphore) to limit concurrent RAG calls.
    """
    await manager.connect(websocket, connection_id)
    try:
        while True:
            data = await websocket.receive_text()
            try:
                message_data = json.loads(data)
            except Exception:
                logger.warning("Received non-json websocket message: %s", data)
                await manager.send_personal_message({"type": "error", "message": "Invalid message format"}, connection_id)
                continue

            logger.debug("Received WebSocket message: %s", message_data)
            msg_type = message_data.get("type", "chat")

            if msg_type == "chat":
                # schedule processing in background to keep loop responsive
                asyncio.create_task(handle_chat_message(websocket, connection_id, message_data))
            elif msg_type == "ping":
                await manager.send_personal_message({"type": "pong", "timestamp": message_data.get("timestamp")}, connection_id)
            elif msg_type == "join_room":
                user_id = message_data.get("user_id")
                if user_id:
                    manager.user_connections.setdefault(str(user_id), [])
                    if connection_id not in manager.user_connections[str(user_id)]:
                        manager.user_connections[str(user_id)].append(connection_id)
            else:
                logger.debug("Unknown websocket message type: %s", msg_type)

    except WebSocketDisconnect:
        manager.disconnect(connection_id)
        logger.info("WebSocket disconnected: %s", connection_id)
    except Exception as e:
        logger.exception("WebSocket error for %s: %s", connection_id, e)
        try:
            manager.disconnect(connection_id)
        except Exception:
            logger.debug("Disconnect failed in websocket error handling")


async def handle_chat_message(websocket: WebSocket, connection_id: str, message_data: dict):
    """
    Handle an incoming chat message. Uses app.state.rag_semaphore to avoid saturating the LLM.
    Creates a temporary ChatService when app.state.chat_service is not available.
    """
    try:
        user_message = (message_data.get("message") or "").strip()
        user_id = message_data.get("user_id")
        conversation_id = message_data.get("conversation_id")

        if not user_message:
            await manager.send_personal_message({"type": "error", "message": "Message cannot be empty"}, connection_id)
            return

        # send typing indicator
        await manager.send_personal_message({"type": "typing", "is_typing": True}, connection_id)

        # Acquire semaphore if present to protect RAG concurrency
        sem: Optional[asyncio.Semaphore] = getattr(app.state, "rag_semaphore", None)
        sem_acquired = False
        sem_timeout = getattr(settings, "RAG_SEMAPHORE_TIMEOUT", 15)

        try:
            if sem:
                try:
                    await asyncio.wait_for(sem.acquire(), timeout=sem_timeout)
                    sem_acquired = True
                except asyncio.TimeoutError:
                    logger.warning("Could not acquire RAG semaphore within %s seconds", sem_timeout)
                    await manager.send_personal_message({"type": "error", "message": "Service busy — réessayez dans quelques instants"}, connection_id)
                    return

            # Resolve ChatService: prefer app.state.chat_service, else create a temp one
            chat_service = getattr(app.state, "chat_service", None)
            temp_service_created = False
            if chat_service is None:
                try:
                    # Try common constructor signatures defensively
                    chat_service = ChatService(None, getattr(app.state, "rag_service", None))
                    temp_service_created = True
                except TypeError:
                    try:
                        chat_service = ChatService(getattr(app.state, "rag_service", None))
                        temp_service_created = True
                    except Exception as e_cs:
                        logger.error("Unable to create ChatService for websocket handling: %s", e_cs)
                        await manager.send_personal_message({"type": "error", "message": "Service temporairement indisponible"}, connection_id)
                        return

            # Call process_message - wrap in timeout to avoid long blocking
            rag_call_timeout = getattr(settings, "RAG_CALL_TIMEOUT_SECONDS", 30)
            try:
                # Some ChatService implementations expect a ChatRequest pydantic instance.
                # To be defensive we pass a dict and let the service adapt.
                proc = chat_service.process_message(user_id, {"message": user_message, "conversation_id": conversation_id})
                if hasattr(proc, "__await__"):
                    response = await asyncio.wait_for(proc, timeout=rag_call_timeout)
                else:
                    response = proc
            except asyncio.TimeoutError:
                logger.warning("RAG/chat processing timed out after %s seconds", rag_call_timeout)
                await manager.send_personal_message({"type": "error", "message": "Le traitement a expiré — réessayez"}, connection_id)
                return
            except Exception as e_proc:
                logger.exception("Error calling chat_service.process_message: %s", e_proc)
                await manager.send_personal_message({"type": "error", "message": "Erreur interne lors du traitement du message"}, connection_id)
                return
            finally:
                # cleanup temporary chat_service if needed
                if temp_service_created and getattr(chat_service, "cleanup", None):
                    try:
                        maybe_awaitable = chat_service.cleanup()
                        if hasattr(maybe_awaitable, "__await__"):
                            await maybe_awaitable
                    except Exception as cleanup_err:
                        logger.debug("Temp ChatService cleanup failed: %s", cleanup_err)

            # Normalize response into dict
            resp_obj = {}
            if isinstance(response, dict):
                resp_obj = response
            else:
                try:
                    resp_obj = {
                        "response": getattr(response, "message", None) or getattr(response, "response", None) or str(response),
                        "message_id": getattr(response, "message_id", None),
                        "conversation_id": getattr(response, "conversation_id", None),
                        "sources": getattr(response, "sources", []) or [],
                        "confidence": getattr(response, "confidence", None),
                        "timestamp": getattr(response, "timestamp", datetime.utcnow()).isoformat()
                    }
                except Exception:
                    resp_obj = {"response": str(response)}

            # Send response back
            await manager.send_personal_message({
                "type": "message",
                "message": resp_obj.get("response", ""),
                "message_id": resp_obj.get("message_id"),
                "conversation_id": resp_obj.get("conversation_id"),
                "sources": resp_obj.get("sources", []),
                "confidence": resp_obj.get("confidence", 0.0),
                "timestamp": resp_obj.get("timestamp", datetime.utcnow().isoformat())
            }, connection_id)

        finally:
            # Release semaphore if we acquired it
            if sem and sem_acquired:
                try:
                    sem.release()
                except Exception:
                    logger.debug("Failed to release semaphore")

            # stop typing indicator
            try:
                await manager.send_personal_message({"type": "typing", "is_typing": False}, connection_id)
            except Exception:
                logger.debug("Failed to send typing=false")

    except Exception as e:
        logger.exception("Error processing chat message: %s", e)
        try:
            await manager.send_personal_message({"type": "typing", "is_typing": False}, connection_id)
        except Exception:
            logger.debug("Failed to send typing=false after error")
        await manager.send_personal_message({"type": "error", "message": "Sorry, I encountered an error processing your message."}, connection_id)


@app.get("/")
async def root():
    return {
        "message": "RAG FAQ Chatbot API",
        "version": settings.APP_VERSION,
        "docs_url": "/docs" if settings.DEBUG else None,
        "status": "online",
        "frontend_urls": {
            "development": ["http://localhost:3000", "http://localhost:5173"],
            "production": settings.CORS_ORIGINS
        }
    }

@app.get("/health")
async def health_check():
    try:
        checks = {
            "database": "ok",
            "embedding_service": "unknown",
            "rag_service": "unknown",
            "websocket_connections": len(manager.active_connections)
        }
        # Check embedding service health
        emb = getattr(app.state, "embedding_service", None)
        if emb:
            try:
                emb_ok = await emb.health_check()
                checks["embedding_service"] = "ok" if emb_ok else "error"
            except Exception as e:
                logger.warning("Embedding health check failed: %s", e)
                checks["embedding_service"] = "error"
        else:
            checks["embedding_service"] = "error"

        # Check rag service health
        rag = getattr(app.state, "rag_service", None)
        if rag:
            try:
                rag_health = await rag.health_check()
                checks["rag_service"] = "ok" if rag_health.get("rag_service") == "healthy" else "error"
            except Exception as e:
                logger.warning("RAG health check failed: %s", e)
                checks["rag_service"] = "error"
        else:
            checks["rag_service"] = "error"

        healthy = all(v == "ok" for k, v in checks.items() if k in ("database", "embedding_service", "rag_service"))
        status_code = "healthy" if healthy else "unhealthy"

        return {
            "status": status_code,
            "checks": checks,
            "timestamp": datetime.utcnow().isoformat(),
            "cors_origins": settings.CORS_ORIGINS,
            "environment": settings.ENVIRONMENT
        }
    except Exception as e:
        logger.exception("Health check failed: %s", e)
        return JSONResponse(status_code=500, content={"status": "unhealthy", "error": str(e), "timestamp": datetime.utcnow().isoformat()})


@app.get("/api/v1/test")
async def api_connection_test():
    return {"success": True, "message": "Backend connection successful", "timestamp": datetime.utcnow().isoformat(), "cors_enabled": True}


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=getattr(settings, "LOG_LEVEL", "info").lower(),
        access_log=True,
        use_colors=True
    )
