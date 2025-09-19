import asyncio
import os
import time
import json
import logging
import inspect
import hashlib
import mimetypes
from datetime import datetime
from typing import List, Optional, Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    Query,
    status,
    Request,
    UploadFile,
    Form,
    File,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError, IntegrityError

from core.config import settings
from core.security import jwt_manager
from core.database import get_db
from api.deps import get_current_active_user
from models.user import User
from schemas.chat import (
    ChatRequest,
    ChatResponse,
    MessageResponse,
    ConversationResponse,
    ConversationCreate,
    ConversationListResponse,
    ChatHistoryResponse,
)
from services.chat_service import ChatService
from services.rag_service import RAGService
from services.embedding_service import EmbeddingService

DocumentService = None
DocumentModel = None
DocumentTypeEnum = None
DocumentChunkModel = None

try:
    from services.document_service import DocumentService  # type: ignore
except Exception:
    DocumentService = None

try:
    from models.document import Document as DocumentModel, DocumentType as DocumentTypeEnum  # type: ignore
except Exception:
    DocumentModel = None
    DocumentTypeEnum = None

try:
    from models.document import DocumentChunk as DocumentChunkModel  # type: ignore
except Exception:
    DocumentChunkModel = None

router = APIRouter()
logger = logging.getLogger(__name__)


def serialize_datetime(obj):
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


def safe_json_dumps(data):
    def default_serializer(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")
    
    return json.dumps(data, default=default_serializer)


def _coerce_to_chat_response(obj: Any, fallback_conv_id: Optional[int] = None) -> dict:
    try:
        if isinstance(obj, dict):
            # Ensure datetime objects are serialized
            result = {}
            for key, value in obj.items():
                result[key] = serialize_datetime(value)
            return result

        if hasattr(obj, "dict"):
            try:
                response_dict = obj.dict()
                # Convert datetime objects
                for key, value in response_dict.items():
                    response_dict[key] = serialize_datetime(value)
                return response_dict
            except Exception:
                response_dict = dict(obj)
                for key, value in response_dict.items():
                    response_dict[key] = serialize_datetime(value)
                return response_dict

        # Extract fields manually
        fields = ["message", "conversation_id", "message_id", "sources", "confidence", "timestamp", "processing_time"]
        out = {}
        for f in fields:
            val = getattr(obj, f, None)
            out[f] = serialize_datetime(val)
        
        # Set defaults
        if out.get("conversation_id") is None:
            out["conversation_id"] = fallback_conv_id or 0
        if out.get("message_id") is None:
            out["message_id"] = 0
        if out.get("message") is None:
            out["message"] = str(obj)
        if out.get("timestamp") is None:
            out["timestamp"] = datetime.utcnow().isoformat()
        if out.get("sources") is None:
            out["sources"] = []
        if out.get("confidence") is None:
            out["confidence"] = 0.0
        if out.get("processing_time") is None:
            out["processing_time"] = 0.0
            
        return out
        
    except Exception as e:
        logger.warning("Unable to coerce service response to ChatResponse: %s", e)
        return {
            "message": str(obj),
            "conversation_id": fallback_conv_id or 0,
            "message_id": 0,
            "sources": [],
            "confidence": 0.0,
            "timestamp": datetime.utcnow().isoformat(),
            "processing_time": 0.0,
        }



def chunk_text(text: str, chunk_size: int = 800, overlap: int = 100) -> List[str]:
    if not text:
        return []
    chunks = []
    i = 0
    length = len(text)
    while i < length:
        end = i + chunk_size
        chunk = text[i:end]
        if chunk.strip():  # Only add non-empty chunks
            chunks.append(chunk.strip())
        i = end - overlap
        if i <= 0 or end >= length:
            break
    return chunks


def clean_text_for_db(text: str) -> str:
    if not text:
        return ""
    
    import re
    import unicodedata
    
    try:
        # Remove surrogate characters
        text = re.sub(r'[\ud800-\udfff]', '', text)
        # Normalize Unicode
        text = unicodedata.normalize('NFKD', text)
        # Ensure valid UTF-8
        text = text.encode('utf-8', errors='ignore').decode('utf-8')
        return text
    except Exception as e:
        logger.warning(f"Error cleaning text: {e}")
        return str(text)


def extract_text_from_pdf(path: str) -> str:
    try:
        from PyPDF2 import PdfReader  # type: ignore
    except Exception as e:
        logger.warning("PyPDF2 not available for PDF extraction: %s", e)
        return ""
    try:
        reader = PdfReader(path)
        pages_text = []
        for p in reader.pages:
            try:
                t = p.extract_text() or ""
                pages_text.append(t)
            except Exception:
                pages_text.append("")
        return "\n".join(pages_text).strip()
    except Exception as e:
        logger.exception("PDF extraction failed: %s", e)
        return ""


@router.post("/message")
async def send_message(
    chat_request: ChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    request: Request = None,
):
    """Send a message and get a response"""
    try:
        logger.info("Processing message for user %s", getattr(current_user, "id", "unknown"))
        logger.debug("Chat request: %s", str(chat_request))

        if not chat_request.message or not chat_request.message.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="Le message ne peut pas être vide"
            )

        async def generate_response():
            embedding_service = None
            try:
                yield f"data: {safe_json_dumps({'stage': 'initializing'})}\n\n"

                embedding_service = EmbeddingService()
                await embedding_service.initialize()
                logger.info("EmbeddingService initialized successfully")

                rag_service = RAGService(embedding_service)
                logger.info("RAGService initialized successfully")

                chat_service = ChatService(db, rag_service)
                logger.info("ChatService initialized successfully")

                yield f"data: {safe_json_dumps({'stage': 'processing'})}\n\n"

                result = await chat_service.process_message(current_user.id, chat_request)
                logger.info("ChatService.process_message completed successfully")

                response_payload = _coerce_to_chat_response(
                    result, 
                    fallback_conv_id=getattr(chat_request, "conversation_id", None)
                )

                # Log the actual response being returned
                logger.info("Returning response: %s", {
                    "message_preview": response_payload.get("message", "")[:100],
                    "conversation_id": response_payload.get("conversation_id"),
                    "sources_count": len(response_payload.get("sources", [])),
                    "confidence": response_payload.get("confidence")
                })

                yield f"data: {safe_json_dumps(response_payload)}\n\n"
                yield f"data: {safe_json_dumps({'done': True})}\n\n"
            
            except Exception as e:
                logger.exception("Error processing message: %s", e)
                yield f"data: {safe_json_dumps({'error': f'Erreur lors du traitement du message: {str(e)}'})}\n\n"
            finally:
                if embedding_service:
                    try:
                        await embedding_service.cleanup()
                    except Exception as cleanup_err:
                        logger.warning("Error during embedding_service.cleanup(): %s", cleanup_err)

        return StreamingResponse(
            generate_response(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "*"
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Unexpected error in send_message: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Erreur interne du serveur"
        )


@router.get("/debug/documents")
async def debug_documents(
    query: str = Query("test"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Debug endpoint to check document indexing"""
    embedding_service = None
    try:
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        rag_service = RAGService(embedding_service)
        await rag_service.initialize()
        
        debug_info = await rag_service.debug_document_search(query)
        
        # Ensure datetime objects are serialized
        if isinstance(debug_info, dict):
            for key, value in debug_info.items():
                debug_info[key] = serialize_datetime(value)
        
        return debug_info
        
    except Exception as e:
        logger.exception("Error in debug_documents: %s", e)
        return {"error": str(e)}
    finally:
        if embedding_service:
            try:
                await embedding_service.cleanup()
            except Exception:
                pass



@router.post("/message/file")
async def send_message_with_file(
    message: str = Form(...),
    chat_id: Optional[str] = Form(None),
    conversation_id: Optional[int] = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Upload a file and process it with a message"""
    # Validations
    if not message or not message.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="Le message ne peut pas être vide"
        )
    if not file or not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="Aucun fichier fourni"
        )

    # Create uploads directory
    uploads_dir = "uploads/data"
    os.makedirs(uploads_dir, exist_ok=True)
    timestamp_tag = int(time.time())
    safe_name = f"{timestamp_tag}_{file.filename}"
    saved_path = os.path.join(uploads_dir, safe_name)

    # Read and save file before streaming response
    file_size = 0
    sha256 = hashlib.sha256()
    try:
        # Reset file cursor
        try:
            await file.seek(0)
        except Exception:
            pass

        # Write file in chunks to avoid memory issues
        with open(saved_path, "wb") as out_f:
            CHUNK = 1024 * 1024  # 1MB chunks
            while True:
                chunk = await file.read(CHUNK)
                if not chunk:
                    break
                out_f.write(chunk)
                file_size += len(chunk)
                sha256.update(chunk)

        file_hash = sha256.hexdigest()
        logger.info("File saved to %s (size=%d, hash=%s)", saved_path, file_size, file_hash[:16] + "...")
        
    except ValueError as ve:
        logger.exception("Failed to read uploaded file (closed): %s", ve)
        raise HTTPException(
            status_code=500, 
            detail="Impossible de lire le fichier téléchargé (fichier fermé)"
        )
    except Exception as e:
        logger.exception("Failed to save uploaded file: %s", e)
        raise HTTPException(
            status_code=500, 
            detail="Erreur lors de la sauvegarde du fichier"
        )

    # Stream the processing response
    async def generate_response():
        embedding_service = None
        try:
            yield f"data: {safe_json_dumps({'stage': 'file_saved', 'filename': file.filename, 'size': file_size})}\n\n"

            # Extract text content
            text_content = ""
            try:
                try:
                    from utils.file_utils import extract_text_from_file
                    text_content = extract_text_from_file(saved_path) or ""
                except Exception:
                    text_content = extract_text_from_pdf(saved_path) or ""
                
                text_content = clean_text_for_db(text_content)
                logger.info("Extracted text length: %s", len(text_content))
                yield f"data: {safe_json_dumps({'stage': 'text_extracted', 'length': len(text_content)})}\n\n"
                
            except Exception as e:
                logger.exception("Text extraction failed: %s", e)
                text_content = ""
                yield f"data: {safe_json_dumps({'warning': 'Extraction de texte échouée'})}\n\n"

            # Resolve conversation ID
            conv_id = None
            if conversation_id:
                conv_id = conversation_id
            elif chat_id:
                try:
                    conv_id = int(chat_id) if chat_id.isdigit() else None
                except Exception:
                    conv_id = None

            # Initialize services
            embedding_service = EmbeddingService()
            await embedding_service.initialize()
            rag_service = RAGService(embedding_service)
            await rag_service.initialize()

            # Get or create conversation
            chat_service = ChatService(db, rag_service)
            try:
                conversation = await chat_service.get_or_create_conversation(current_user.id, conv_id)
                yield f"data: {safe_json_dumps({'stage': 'conversation_ready', 'conversation_id': getattr(conversation, 'id', None)})}\n\n"
            except Exception as e:
                logger.exception("Failed to get/create conversation: %s", e)
                yield f"data: {safe_json_dumps({'error': 'Erreur conversation'})}\n\n"
                return

            # Create document record
            document = None
            try:
                if DocumentService is not None:
                    try:
                        ds = DocumentService(db)
                        document = ds.create_document(
                            uploaded_by=current_user.id,
                            filename=file.filename,
                            file_path=saved_path,
                            content=text_content,
                            content_type=(file.content_type or mimetypes.guess_type(file.filename)[0]),
                            size=file_size,
                            metadata={
                                "source": "upload",
                                "conversation_id": conversation.id,
                                "original_filename": file.filename,
                                "file_hash": file_hash
                            }
                        )
                        logger.info("Document created via DocumentService id=%s", getattr(document, "id", None))
                    except Exception as e:
                        logger.warning("DocumentService.create_document failed: %s", e)
                        db.rollback()
                        document = None

                # Fallback to direct model creation
                if document is None and DocumentModel is not None:
                    try:
                        existing = None
                        if file_hash:
                            existing = db.query(DocumentModel).filter(
                                getattr(DocumentModel, "file_hash", None) == file_hash
                            ).first()
                        
                        if existing:
                            document = existing
                        else:
                            doc_kwargs = {
                                "filename": file.filename or "unknown_file",
                                "original_filename": file.filename or "unknown_file",
                                "file_path": saved_path,
                                "file_size": int(file_size or 0),
                                "file_hash": file_hash,
                                "content": text_content[:100000] if text_content else "",
                                "mime_type": file.content_type or mimetypes.guess_type(file.filename)[0] or "application/octet-stream",
                                "uploaded_by": current_user.id,
                                "is_active": True,
                                "is_public": False
                            }
                            doc = DocumentModel(**doc_kwargs)
                            db.add(doc)
                            db.commit()
                            db.refresh(doc)
                            document = doc
                    except Exception as e:
                        logger.exception("Error creating document directly: %s", e)
                        db.rollback()

                yield f"data: {safe_json_dumps({'stage': 'document_ready', 'document_id': getattr(document, 'id', None) if document else None})}\n\n"
                
            except Exception as e:
                logger.exception("Unhandled error when creating document: %s", e)
                db.rollback()
                yield f"data: {safe_json_dumps({'warning': 'Document non créé, procédé sans'})}\n\n"

            chunks = []
            if text_content and text_content.strip():
                try:
                    # Try to use utility function first
                    try:
                        import utils.file_utils as uf
                        util_chunk = getattr(uf, "chunk_text", None)
                        if callable(util_chunk):
                            chunks = util_chunk(text_content)
                        else:
                            chunks = chunk_text(text_content, chunk_size=800, overlap=100)
                    except Exception:
                        chunks = chunk_text(text_content, chunk_size=800, overlap=100)
                    
                    # Filter out empty chunks
                    chunks = [chunk.strip() for chunk in chunks if chunk.strip()]
                    
                    yield f"data: {safe_json_dumps({'stage': 'chunks_created', 'count': len(chunks)})}\n\n"
                    logger.info("Created %d non-empty chunks from text content", len(chunks))
                    
                except Exception as e:
                    logger.exception("Chunking failed: %s", e)
                    chunks = []
                    yield f"data: {safe_json_dumps({'warning': 'Chunking échoué'})}\n\n"
            else:
                logger.warning("No text content available for chunking")
                yield f"data: {safe_json_dumps({'stage': 'no_chunks'})}\n\n"

            # IMPROVED: Index chunks with comprehensive error handling and verification
            chunk_ids = []
            indexed_count = 0
            
            if chunks:
                try:
                    yield f"data: {safe_json_dumps({'stage': 'indexing_chunks', 'total': len(chunks)})}\n\n"
                    
                    # Prepare all chunks for batch indexing
                    chunk_texts = []
                    chunk_metadatas = []
                    chunk_doc_ids = []
                    
                    for idx, chunk in enumerate(chunks):
                        chunk_texts.append(chunk)
                        chunk_doc_ids.append(f"doc_{document.id if document else 'temp'}_{idx}_{int(time.time())}")
                        
                        # Create comprehensive metadata
                        metadata = {
                            "document_id": str(document.id) if document else None,
                            "filename": file.filename,
                            "source_file": file.filename,  # Add both for compatibility
                            "chunk_index": idx,
                            "conversation_id": str(conversation.id),
                            "source": "upload",
                            "file_hash": file_hash,
                            "upload_timestamp": datetime.utcnow().isoformat(),
                            "user_id": str(current_user.id),
                            "chunk_size": len(chunk),
                            "word_count": len(chunk.split())
                        }
                        chunk_metadatas.append(metadata)
                        
                        # Store chunk in DB if using DocumentChunkModel
                        if DocumentChunkModel and document:
                            try:
                                db_chunk = DocumentChunkModel(
                                    document_id=document.id,
                                    chunk_index=idx,
                                    content=chunk,
                                    chunk_size=len(chunk),
                                    word_count=len(chunk.split()),
                                    metadata={
                                        "source": "upload", 
                                        "hash": hashlib.sha256(chunk.encode()).hexdigest(),
                                        "upload_timestamp": datetime.utcnow().isoformat()
                                    }
                                )
                                db.add(db_chunk)
                                db.commit()
                                db.refresh(db_chunk)
                                chunk_ids.append(db_chunk.id)
                                logger.debug("Saved chunk %d to database", idx)
                            except Exception as e:
                                logger.warning("Failed to save chunk %d to DB: %s", idx, e)
                                db.rollback()

                    # Batch index all chunks at once with verification
                    logger.info("Starting batch indexing of %d chunks", len(chunk_texts))
                    
                    success = await embedding_service.add_texts(
                        texts=chunk_texts,
                        metadatas=chunk_metadatas,
                        ids=chunk_doc_ids,
                        batch_size=16  # Smaller batch size for better reliability
                    )
                    
                    if success:
                        indexed_count = len(chunks)
                        logger.info("✅ Successfully indexed %d chunks for document %s", 
                                  indexed_count, document.id if document else "temp")
                        yield f"data: {safe_json_dumps({'stage': 'chunks_indexed', 'count': indexed_count, 'success': True})}\n\n"
                    else:
                        logger.error("❌ Failed to index chunks")
                        yield f"data: {safe_json_dumps({'stage': 'chunks_indexed', 'count': 0, 'success': False})}\n\n"
                        
                    # CRITICAL: Extended wait for ChromaDB to fully sync
                    logger.info("Waiting for ChromaDB synchronization...")
                    await asyncio.sleep(2.0)  # Longer wait time
                    
                    # Force collection sync
                    sync_success = await embedding_service.force_collection_sync()
                    logger.info("Force sync result: %s", sync_success)
                    yield f"data: {safe_json_dumps({'stage': 'sync_completed', 'success': sync_success})}\n\n"
                        
                except Exception as e:
                    logger.exception("Error during batch indexing: %s", e)
                    yield f"data: {safe_json_dumps({'warning': f'Indexing failed: {str(e)}'})}\n\n"

            # COMPREHENSIVE: Test search with multiple strategies
            search_results_found = 0
            if indexed_count > 0:
                try:
                    yield f"data: {safe_json_dumps({'stage': 'testing_search'})}\n\n"
                    
                    # Test 1: Search with filename filter and very low threshold
                    logger.info("🔍 Testing search strategy 1: filename filter + low threshold")
                    test_results_1 = await embedding_service.search_similar_documents(
                        query=message,
                        top_k=10,
                        threshold=0.0,  # Lowest possible threshold
                        filter_metadata={"filename": file.filename}
                    )
                    search_results_found = len(test_results_1)
                    logger.info("Search test 1 found %d results", search_results_found)
                    
                    # Test 2: Search with conversation filter
                    if search_results_found == 0:
                        logger.info("🔍 Testing search strategy 2: conversation filter")
                        test_results_2 = await embedding_service.search_similar_documents(
                            query=message,
                            top_k=10,
                            threshold=0.0,
                            filter_metadata={"conversation_id": str(conversation.id)}
                        )
                        search_results_found = len(test_results_2)
                        logger.info("Search test 2 found %d results", search_results_found)
                    
                    # Test 3: Search without any filters
                    if search_results_found == 0:
                        logger.info("🔍 Testing search strategy 3: no filters")
                        test_results_3 = await embedding_service.search_similar_documents(
                            query=message,
                            top_k=10,
                            threshold=0.0
                        )
                        search_results_found = len(test_results_3)
                        logger.info("Search test 3 found %d results", search_results_found)
                    
                    # Test 4: Direct collection query to check if documents exist
                    if search_results_found == 0:
                        logger.info("🔍 Testing search strategy 4: direct collection check")
                        try:
                            collection_debug = await embedding_service.debug_collection_contents(limit=20)
                            logger.info("Collection debug info: %s", collection_debug)
                            yield f"data: {safe_json_dumps({'stage': 'collection_debug', 'info': collection_debug})}\n\n"
                        except Exception as e:
                            logger.exception("Collection debug failed: %s", e)
                    
                    yield f"data: {safe_json_dumps({'stage': 'search_test_complete', 'results_found': search_results_found})}\n\n"
                    
                    if search_results_found == 0:
                        logger.warning("⚠️ All search strategies failed - documents may not be properly indexed")
                        yield f"data: {safe_json_dumps({'warning': 'Aucun résultat trouvé lors des tests de recherche'})}\n\n"
                    else:
                        logger.info("✅ Search verification successful - %d results found", search_results_found)
                        
                except Exception as e:
                    logger.exception("Search test failed: %s", e)
                    yield f"data: {safe_json_dumps({'warning': f'Search test failed: {str(e)}'})}\n\n"

            # Generate chat response with enhanced RAG
            try:
                # Create a modified RAG service with very low threshold for recent uploads
                original_threshold = rag_service.similarity_threshold
                rag_service.similarity_threshold = 0.05 if search_results_found > 0 else original_threshold
                
                chat_request = ChatRequest(
                    message=message,
                    conversation_id=conversation.id,
                    conversation_history=chat_service.get_conversation_history(conversation.id)
                )
                yield f"data: {safe_json_dumps({'stage': 'generating_response'})}\n\n"
                
                result = await chat_service.process_message(current_user.id, chat_request)
                
                # Restore original threshold
                rag_service.similarity_threshold = original_threshold
                
                response_payload = _coerce_to_chat_response(result)
                
                # Enhanced response data
                data = {
                    "message": response_payload.get("message", ""),
                    "sources": response_payload.get("sources", []),
                    "confidence": response_payload.get("confidence", 0.0),
                    "search_results_used": search_results_found,
                    "chunks_indexed": indexed_count,
                }
                yield f"data: {safe_json_dumps(data)}\n\n"
                
            except Exception as e:
                logger.exception("Error generating chat response: %s", e)
                yield f"data: {safe_json_dumps({'error': f'Erreur génération réponse: {str(e)}'})}\n\n"

            # Final response with comprehensive stats
            file_processed = {
                "filename": file.filename,
                "content_type": (file.content_type or mimetypes.guess_type(file.filename)[0]),
                "size": file_size,
                "saved_path": saved_path,
                "document_id": getattr(document, "id", None),
                "file_hash": file_hash,
                "chunks_created": len(chunks),
                "chunks_indexed": indexed_count,
                "search_results_found": search_results_found,
                "indexing_success": indexed_count > 0,
                "search_success": search_results_found > 0
            }
            yield f"data: {safe_json_dumps({'done': True, 'file_processed': file_processed})}\n\n"

        except Exception as e:
            logger.exception("Error processing file message: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            yield f"data: {safe_json_dumps({'error': str(e)})}\n\n"
        finally:
            if embedding_service:
                try:
                    await embedding_service.cleanup()
                except Exception:
                    logger.debug("EmbeddingService cleanup error ignored")

    return StreamingResponse(
        generate_response(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "*"
        }
    )



@router.get("/debug/search")
async def debug_search(
    query: str = Query("test query"),
    conversation_id: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Debug search functionality"""
    embedding_service = None
    try:
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        debug_info = await embedding_service.debug_search_with_query(query, conversation_id)
        
        return debug_info
        
    except Exception as e:
        logger.exception("Error in debug_search: %s", e)
        return {"error": str(e)}
    finally:
        if embedding_service:
            try:
                await embedding_service.cleanup()
            except Exception:
                pass

@router.get("/debug/collection")
async def debug_collection(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Debug collection contents"""
    embedding_service = None
    try:
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        debug_info = await embedding_service.debug_collection_contents(limit)
        
        return debug_info
        
    except Exception as e:
        logger.exception("Error in debug_collection: %s", e)
        return {"error": str(e)}
    finally:
        if embedding_service:
            try:
                await embedding_service.cleanup()
            except Exception:
                pass



@router.post("/message/stream")
async def send_message_stream(
    chat_request: ChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Send a message and get a streaming response"""
    if not chat_request.message or not chat_request.message.strip():
        async def error_response():
            yield f"data: {safe_json_dumps({'error': 'Le message ne peut pas être vide'})}\n\n"
        return StreamingResponse(
            error_response(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive"}
        )

    async def generate_response():
        embedding_service = None
        try:
            logger.info("Processing streaming message for user %s", getattr(current_user, "id", "unknown"))

            embedding_service = EmbeddingService()
            await embedding_service.initialize()

            rag_service = RAGService(embedding_service)
            chat_service = ChatService(db, rag_service)

            conversation = chat_service.get_or_create_conversation(
                current_user.id, 
                chat_request.conversation_id
            )

            user_message = chat_service.create_message(
                conversation.id, 
                current_user.id, 
                chat_request.message, 
                "user"
            )

            history = chat_service.get_conversation_history(conversation.id)

            full_response = ""
            async for chunk in rag_service.generate_response_stream(
                query=chat_request.message,
                user_id=current_user.id,
                conversation_id=conversation.id,
                conversation_history=history
            ):
                if not isinstance(chunk, dict):
                    try:
                        chunk = json.loads(chunk)
                    except Exception:
                        chunk = {"content": str(chunk)}

                if "content" in chunk:
                    full_response += chunk["content"]
                    yield f"data: {safe_json_dumps({'chunk': chunk['content'], 'conversation_id': conversation.id})}\n\n"
                elif "error" in chunk:
                    yield f"data: {safe_json_dumps({'error': chunk['error']})}\n\n"
                    break

            if full_response:
                assistant_message = chat_service.create_message(
                    conversation.id, 
                    current_user.id, 
                    full_response, 
                    "assistant"
                )
                yield f"data: {safe_json_dumps({'done': True, 'message_id': getattr(assistant_message, 'id', 0)})}\n\n"

            logger.info("Streaming message processed successfully for user %s", current_user.id)

        except Exception as e:
            logger.exception("Error in streaming response: %s", e)
            yield f"data: {safe_json_dumps({'error': f'Erreur lors du traitement: {str(e)}'})}\n\n"
        finally:
            if embedding_service:
                try:
                    await embedding_service.cleanup()
                except Exception as cleanup_error:
                    logger.warning("Error during embedding service cleanup: %s", cleanup_error)

    return StreamingResponse(
        generate_response(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "*"
        }
    )


@router.get("/debug/chromadb-status")
async def debug_chromadb_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Comprehensive ChromaDB diagnostic endpoint"""
    embedding_service = None
    diagnostic_info = {
        "timestamp": datetime.utcnow().isoformat(),
        "user_id": current_user.id,
        "embedding_service": {},
        "collection_info": {},
        "search_tests": {},
        "recent_documents": {}
    }
    
    try:
        # Initialize embedding service
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        diagnostic_info["embedding_service"] = {
            "status": "initialized",
            "model_name": embedding_service.model_name,
            "initialized": embedding_service._initialized
        }
        
        # Get collection information
        try:
            collection_info = await embedding_service.get_collection_info()
            diagnostic_info["collection_info"] = collection_info
            
            # Get detailed collection contents
            if collection_info.get("document_count", 0) > 0:
                debug_contents = await embedding_service.debug_collection_contents(limit=50)
                diagnostic_info["collection_contents"] = debug_contents
            
        except Exception as e:
            diagnostic_info["collection_info"] = {"error": str(e)}
        
        # Test basic embedding generation
        try:
            test_embedding = await embedding_service.generate_embedding("test query")
            diagnostic_info["embedding_test"] = {
                "success": True,
                "embedding_length": len(test_embedding) if test_embedding else 0,
                "sample_values": test_embedding[:5] if test_embedding else []
            }
        except Exception as e:
            diagnostic_info["embedding_test"] = {"error": str(e)}
        
        # Test various search scenarios
        test_queries = ["test", "name", "age", "information"]
        for query in test_queries:
            try:
                # Test with different thresholds
                for threshold in [0.0, 0.1, 0.3]:
                    results = await embedding_service.search_similar_documents(
                        query=query,
                        top_k=5,
                        threshold=threshold
                    )
                    
                    test_key = f"{query}_threshold_{threshold}"
                    diagnostic_info["search_tests"][test_key] = {
                        "results_count": len(results),
                        "top_scores": [r.get("similarity_score", 0) for r in results[:3]]
                    }
            except Exception as e:
                diagnostic_info["search_tests"][f"{query}_error"] = str(e)
        
        # Check recent documents in database
        try:
            if DocumentModel:
                recent_docs = db.query(DocumentModel).filter(
                    DocumentModel.uploaded_by == current_user.id
                ).order_by(DocumentModel.created_at.desc()).limit(10).all()
                
                diagnostic_info["recent_documents"] = {
                    "count": len(recent_docs),
                    "documents": [
                        {
                            "id": doc.id,
                            "filename": getattr(doc, 'filename', 'Unknown'),
                            "file_size": getattr(doc, 'file_size', 0),
                            "created_at": getattr(doc, 'created_at', '').isoformat() if hasattr(getattr(doc, 'created_at', ''), 'isoformat') else str(getattr(doc, 'created_at', '')),
                            "file_hash": getattr(doc, 'file_hash', '')[:16] + "..." if getattr(doc, 'file_hash', '') else ""
                        }
                        for doc in recent_docs
                    ]
                }
        except Exception as e:
            diagnostic_info["recent_documents"] = {"error": str(e)}
        
        # Force sync and recheck
        try:
            sync_result = await embedding_service.force_collection_sync()
            diagnostic_info["sync_test"] = {
                "success": sync_result,
                "post_sync_count": await embedding_service.get_collection_stats()
            }
        except Exception as e:
            diagnostic_info["sync_test"] = {"error": str(e)}
        
        return diagnostic_info
        
    except Exception as e:
        logger.exception("Diagnostic endpoint failed: %s", e)
        diagnostic_info["global_error"] = str(e)
        return diagnostic_info
    finally:
        if embedding_service:
            try:
                await embedding_service.cleanup()
            except Exception:
                pass

@router.post("/debug/test-indexing")
async def debug_test_indexing(
    test_text: str = "This is a test document for debugging indexing issues.",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Test document indexing with a simple text"""
    embedding_service = None
    test_results = {
        "timestamp": datetime.utcnow().isoformat(),
        "test_text": test_text,
        "steps": []
    }
    
    try:
        # Step 1: Initialize service
        test_results["steps"].append({"step": "initializing", "status": "started"})
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        test_results["steps"].append({"step": "initializing", "status": "completed"})
        
        # Step 2: Generate embedding
        test_results["steps"].append({"step": "embedding_generation", "status": "started"})
        test_embedding = await embedding_service.generate_embedding(test_text)
        test_results["steps"].append({
            "step": "embedding_generation", 
            "status": "completed",
            "embedding_length": len(test_embedding) if test_embedding else 0
        })
        
        # Step 3: Index the text
        test_results["steps"].append({"step": "indexing", "status": "started"})
        test_id = f"debug_test_{int(time.time())}_{current_user.id}"
        test_metadata = {
            "source": "debug_test",
            "user_id": str(current_user.id),
            "timestamp": datetime.utcnow().isoformat(),
            "test_id": test_id
        }
        
        success = await embedding_service.add_texts(
            texts=[test_text],
            metadatas=[test_metadata],
            ids=[test_id]
        )
        test_results["steps"].append({
            "step": "indexing", 
            "status": "completed" if success else "failed",
            "success": success
        })
        
        # Step 4: Force sync
        test_results["steps"].append({"step": "sync", "status": "started"})
        sync_result = await embedding_service.force_collection_sync()
        test_results["steps"].append({
            "step": "sync", 
            "status": "completed",
            "success": sync_result
        })
        
        # Step 5: Wait and test search
        await asyncio.sleep(1.0)
        test_results["steps"].append({"step": "search_test", "status": "started"})
        
        search_results = await embedding_service.search_similar_documents(
            query=test_text,
            top_k=5,
            threshold=0.0
        )
        
        test_results["steps"].append({
            "step": "search_test", 
            "status": "completed",
            "results_found": len(search_results),
            "top_scores": [r.get("similarity_score", 0) for r in search_results[:3]]
        })
        
        # Step 6: Test specific ID retrieval
        test_results["steps"].append({"step": "id_retrieval", "status": "started"})
        try:
            loop = asyncio.get_event_loop()
            direct_result = await loop.run_in_executor(
                embedding_service.executor,
                lambda: embedding_service.collection.get(ids=[test_id], include=["documents", "metadatas"])
            )
            
            retrieved_ids = direct_result.get("ids", [])
            test_results["steps"].append({
                "step": "id_retrieval",
                "status": "completed", 
                "found_by_id": len(retrieved_ids) > 0,
                "retrieved_ids": retrieved_ids
            })
        except Exception as e:
            test_results["steps"].append({
                "step": "id_retrieval",
                "status": "failed",
                "error": str(e)
            })
        
        # Step 7: Collection stats
        test_results["steps"].append({"step": "collection_stats", "status": "started"})
        collection_stats = await embedding_service.get_collection_stats()
        test_results["steps"].append({
            "step": "collection_stats",
            "status": "completed",
            "stats": collection_stats
        })
        
        # Final assessment
        indexing_successful = success
        search_successful = len(search_results) > 0
        
        test_results["summary"] = {
            "indexing_successful": indexing_successful,
            "search_successful": search_successful,
            "overall_success": indexing_successful and search_successful,
            "test_id_used": test_id
        }
        
        return test_results
        
    except Exception as e:
        logger.exception("Test indexing failed: %s", e)
        test_results["error"] = str(e)
        test_results["steps"].append({
            "step": "error",
            "status": "failed",
            "error": str(e)
        })
        return test_results
    finally:
        if embedding_service:
            try:
                await embedding_service.cleanup()
            except Exception:
                pass

@router.post("/debug/fix-chromadb")
async def debug_fix_chromadb(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Attempt to fix common ChromaDB issues"""
    embedding_service = None
    fix_results = {
        "timestamp": datetime.utcnow().isoformat(),
        "user_id": current_user.id,
        "fixes_attempted": []
    }
    
    try:
        # Initialize service
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        # Fix 1: Clear and recreate collection
        fix_results["fixes_attempted"].append({"fix": "recreate_collection", "status": "started"})
        try:
            # Delete existing collection
            collection_name = getattr(settings, "CHROMADB_COLLECTION_NAME", "faq_documents")
            try:
                embedding_service.chroma_client.delete_collection(name=collection_name)
                await asyncio.sleep(1.0)
            except Exception as e:
                logger.info("Collection deletion failed (might not exist): %s", e)
            
            # Recreate collection
            embedding_service.collection = await embedding_service._get_or_create_collection()
            
            fix_results["fixes_attempted"].append({
                "fix": "recreate_collection", 
                "status": "completed",
                "success": True
            })
        except Exception as e:
            fix_results["fixes_attempted"].append({
                "fix": "recreate_collection", 
                "status": "failed",
                "error": str(e)
            })
        
        # Fix 2: Test basic functionality
        fix_results["fixes_attempted"].append({"fix": "test_basic_functionality", "status": "started"})
        try:
            # Add a test document
            test_success = await embedding_service.add_texts(
                texts=["Test document for ChromaDB fix verification"],
                metadatas=[{"source": "fix_test", "user_id": str(current_user.id)}],
                ids=[f"fix_test_{int(time.time())}"]
            )
            
            # Wait and test search
            await asyncio.sleep(1.0)
            search_results = await embedding_service.search_similar_documents(
                query="Test document",
                top_k=5,
                threshold=0.0
            )
            
            fix_results["fixes_attempted"].append({
                "fix": "test_basic_functionality",
                "status": "completed",
                "indexing_success": test_success,
                "search_results": len(search_results),
                "overall_success": test_success and len(search_results) > 0
            })
        except Exception as e:
            fix_results["fixes_attempted"].append({
                "fix": "test_basic_functionality",
                "status": "failed", 
                "error": str(e)
            })
        
        # Fix 3: Re-index recent user documents
        fix_results["fixes_attempted"].append({"fix": "reindex_recent_documents", "status": "started"})
        reindexed_count = 0
        try:
            if DocumentModel:
                recent_docs = db.query(DocumentModel).filter(
                    DocumentModel.uploaded_by == current_user.id,
                    DocumentModel.is_active == True
                ).order_by(DocumentModel.created_at.desc()).limit(5).all()
                
                for doc in recent_docs:
                    try:
                        content = getattr(doc, 'content', '') or ''
                        if content and content.strip():
                            # Chunk the content
                            chunks = chunk_text(content, chunk_size=800, overlap=100)
                            if chunks:
                                # Prepare metadata
                                metadatas = []
                                ids = []
                                for idx, chunk in enumerate(chunks):
                                    ids.append(f"reindex_{doc.id}_{idx}_{int(time.time())}")
                                    metadatas.append({
                                        "document_id": str(doc.id),
                                        "filename": getattr(doc, 'filename', 'unknown'),
                                        "source_file": getattr(doc, 'filename', 'unknown'),
                                        "chunk_index": idx,
                                        "source": "reindex",
                                        "user_id": str(current_user.id)
                                    })
                                
                                # Index chunks
                                success = await embedding_service.add_texts(
                                    texts=chunks,
                                    metadatas=metadatas,
                                    ids=ids
                                )
                                
                                if success:
                                    reindexed_count += 1
                                    logger.info("Re-indexed document %s", doc.id)
                    except Exception as doc_error:
                        logger.warning("Failed to re-index document %s: %s", doc.id, doc_error)
                
            fix_results["fixes_attempted"].append({
                "fix": "reindex_recent_documents",
                "status": "completed",
                "documents_reindexed": reindexed_count
            })
        except Exception as e:
            fix_results["fixes_attempted"].append({
                "fix": "reindex_recent_documents",
                "status": "failed",
                "error": str(e)
            })
        
        # Final verification
        fix_results["fixes_attempted"].append({"fix": "final_verification", "status": "started"})
        try:
            final_stats = await embedding_service.get_collection_stats()
            final_search = await embedding_service.search_similar_documents(
                query="test verification",
                top_k=10,
                threshold=0.0
            )
            
            fix_results["fixes_attempted"].append({
                "fix": "final_verification",
                "status": "completed",
                "collection_stats": final_stats,
                "search_results_count": len(final_search)
            })
            
            # Overall assessment
            fix_results["summary"] = {
                "collection_working": final_stats.get("total_chunks", 0) > 0,
                "search_working": len(final_search) > 0,
                "documents_reindexed": reindexed_count,
                "recommendation": "ChromaDB has been reset and basic functionality restored" if len(final_search) > 0 else "Issues persist - may need manual intervention"
            }
            
        except Exception as e:
            fix_results["fixes_attempted"].append({
                "fix": "final_verification",
                "status": "failed",
                "error": str(e)
            })
        
        return fix_results
        
    except Exception as e:
        logger.exception("ChromaDB fix attempt failed: %s", e)
        fix_results["error"] = str(e)
        return fix_results
    finally:
        if embedding_service:
            try:
                await embedding_service.cleanup()
            except Exception:
                pass