# backend/api/v1/endpoints/documents.py
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, File, UploadFile, Form, status, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from pathlib import Path
import os
import uuid
from datetime import datetime
import logging

from core.database import get_db
from core.config import settings
from api.deps import get_current_user, get_current_admin_user
from models.user import User
from models.document import EmbeddingStatus
from schemas.document import (
    DocumentResponse, 
    DocumentListResponse,
    DocumentStatusResponse
)
from services.document_service import DocumentService
from services.embedding_service import EmbeddingService

router = APIRouter()
logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".pdf", ".txt", ".docx", ".md"}


@router.post("/upload", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    category: Optional[str] = Form("general"),
    tags: Optional[str] = Form(None),
    auto_process: bool = Form(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """
    Upload and process a document for RAG.
    Frontend Integration: Main document upload endpoint for admin users.
    """
    file_path = None
    try:
        logger.info(f"Document upload started by user {current_user.id}")
        
        # Validate file
        if not file.filename:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Aucun fichier fourni"
            )
        
        file_extension = Path(file.filename).suffix.lower()
        if file_extension not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Type de fichier non autorise. Supportes: {', '.join(ALLOWED_EXTENSIONS)}"
            )
        
        
        # Stream-read and write file to disk (safer for large / binary files)
        unique_filename = f"{uuid.uuid4()}_{file.filename}"
        upload_dir = Path(getattr(settings, 'UPLOAD_DIR', 'uploads'))
        upload_dir.mkdir(parents=True, exist_ok=True)
        file_path = upload_dir / unique_filename

        # Write in chunks to avoid loading entire file into memory
        try:
            total_written = 0
            with open(file_path, "wb") as buffer:
                while True:
                    chunk = await file.read(1024 * 1024)  # 1 MB chunks
                    if not chunk:
                        break
                    buffer.write(chunk)
                    total_written += len(chunk)
        except Exception as e:
            logger.error(f"Error writing file to disk: {e}")
            # cleanup partial file
            if file_path.exists():
                try:
                    os.remove(file_path)
                except Exception:
                    pass
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Erreur lors de la sauvegarde du fichier"
            )

        # Verify file was written correctly and size limit
        max_size = getattr(settings, 'MAX_FILE_SIZE', 10*1024*1024)
        if total_written == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Le fichier est vide")
        if total_written > max_size:
            # remove the file
            try:
                os.remove(file_path)
            except Exception:
                pass
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                detail=f"Fichier trop volumineux. Taille maximum: {max_size // (1024*1024)}MB")

        
        # Process document
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        document_service = DocumentService(db, embedding_service)
        
        tags_list = [tag.strip() for tag in tags.split(",")] if tags else None
        
        result = await document_service.process_document(
            str(file_path),
            current_user.id,
            category,
            tags_list
        )
        
        if not result.success:
            if file_path and file_path.exists():
                try:
                    os.remove(file_path)
                except Exception as cleanup_error:
                    logger.warning(f"Failed to cleanup file after processing error: {cleanup_error}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.error_message or "Erreur lors du traitement du document"
            )
        
        document = document_service.get_document(result.document_id, current_user.id)
        
        await embedding_service.cleanup()
        
        logger.info(f"Document uploaded successfully: {document.id}")
        
        return DocumentResponse(
            id=document.id,
            filename=document.filename,
            original_filename=document.original_filename,
            file_size=document.file_size,
            document_type=document.document_type,
            embeddings_status=document.embeddings_status,
            category=document.category,
            tags=document.tags or [],
            word_count=document.word_count,
            chunk_count=document.chunk_count,
            created_at=document.created_at,
            updated_at=document.updated_at,
            processed_at=document.processed_at,
            error_message=document.error_message
        )
        
    except HTTPException:
        # Clean up file on HTTP exceptions
        if file_path and file_path.exists():
            try:
                os.remove(file_path)
            except Exception as cleanup_error:
                logger.warning(f"Failed to cleanup file after HTTP error: {cleanup_error}")
        raise
    except Exception as e:
        logger.exception(f"Document upload error: {e}")
        # Clean up file on unexpected exceptions
        if file_path and file_path.exists():
            try:
                os.remove(file_path)
            except Exception as cleanup_error:
                logger.warning(f"Failed to cleanup file after unexpected error: {cleanup_error}")
        
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors du telechargement: {str(e)}"
        )


@router.get("/", response_model=DocumentListResponse)
async def list_documents(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    category: Optional[str] = Query(None),
    status_filter: Optional[EmbeddingStatus] = Query(None),
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get list of user's documents.
    Frontend Integration: Provides documents list for the documents management page.
    """
    try:
        logger.info(f"Getting documents list for user {current_user.id}")
        
        document_service = DocumentService(db)
        
        documents = document_service.get_documents(
            current_user.id,
            limit,
            skip,
            status_filter
        )
        
        # Filter by search term if provided
        if search:
            documents = [
                doc for doc in documents 
                if search.lower() in doc.original_filename.lower() or 
                   (doc.category and search.lower() in doc.category.lower())
            ]
        
        # Filter by category if provided
        if category:
            documents = [doc for doc in documents if doc.category == category]
        
        total = len(documents) + skip
        
        document_responses = []
        for doc in documents:
            document_responses.append(DocumentResponse(
                id=doc.id,
                filename=doc.filename,
                original_filename=doc.original_filename,
                file_size=doc.file_size,
                document_type=doc.document_type,
                embeddings_status=doc.embeddings_status,
                category=doc.category,
                tags=doc.tags or [],
                word_count=doc.word_count,
                chunk_count=doc.chunk_count,
                created_at=doc.created_at,
                updated_at=doc.updated_at,
                processed_at=doc.processed_at,
                error_message=doc.error_message
            ))
        
        return DocumentListResponse(
            documents=document_responses,
            total=total,
            skip=skip,
            limit=limit
        )
        
    except Exception as e:
        logger.exception(f"Error getting documents list: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la recuperation des documents: {str(e)}"
        )


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get document details.
    Frontend Integration: Provides detailed document information.
    """
    try:
        document_service = DocumentService(db)
        document = document_service.get_document(document_id, current_user.id)
        
        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document non trouve"
            )
        
        return DocumentResponse(
            id=document.id,
            filename=document.filename,
            original_filename=document.original_filename,
            file_size=document.file_size,
            document_type=document.document_type,
            embeddings_status=document.embeddings_status,
            category=document.category,
            tags=document.tags or [],
            word_count=document.word_count,
            chunk_count=document.chunk_count,
            created_at=document.created_at,
            updated_at=document.updated_at,
            processed_at=document.processed_at,
            error_message=document.error_message
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting document: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la recuperation du document: {str(e)}"
        )


@router.delete("/{document_id}")
async def delete_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user)
):
    """
    Delete a document.
    Frontend Integration: Allows admin users to remove documents.
    """
    try:
        logger.info(f"Deleting document {document_id} by user {current_user.id}")
        
        document_service = DocumentService(db)
        
        if not document_service.delete_document(document_id, current_user.id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document non trouve"
            )
        
        logger.info(f"Document {document_id} deleted successfully")
        
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"message": "Document supprime avec succès"}
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error deleting document: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la suppression: {str(e)}"
        )


@router.post("/{document_id}/reprocess", response_model=DocumentResponse)
async def reprocess_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user)
):
    """
    Reprocess a document (re-generate embeddings).
    Frontend Integration: Allows admin users to reprocess failed documents.
    """
    try:
        logger.info(f"Reprocessing document {document_id} by user {current_user.id}")
        
        document_service = DocumentService(db)
        document = document_service.get_document(document_id, current_user.id)
        
        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document non trouve"
            )
        
        embedding_service = EmbeddingService()
        await embedding_service.initialize()
        
        document_service_with_embedding = DocumentService(db, embedding_service)
        
        # Delete existing embeddings
        await embedding_service.delete_document(str(document_id))
        
        # Mark as pending
        document.mark_as_pending()
        db.commit()
        
        # Reprocess
        result = await document_service_with_embedding.process_document(
            document.file_path,
            current_user.id,
            document.category,
            document.tags
        )
        
        await embedding_service.cleanup()
        
        if not result.success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.error_message or "Erreur lors du retraitement"
            )
        
        db.refresh(document)
        
        logger.info(f"Document {document_id} reprocessed successfully")
        
        return DocumentResponse(
            id=document.id,
            filename=document.filename,
            original_filename=document.original_filename,
            file_size=document.file_size,
            document_type=document.document_type,
            embeddings_status=document.embeddings_status,
            category=document.category,
            tags=document.tags or [],
            word_count=document.word_count,
            chunk_count=document.chunk_count,
            created_at=document.created_at,
            updated_at=document.updated_at,
            processed_at=document.processed_at,
            error_message=document.error_message
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error reprocessing document: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors du retraitement: {str(e)}"
        )


@router.get("/{document_id}/status", response_model=DocumentStatusResponse)
async def get_document_status(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get document processing status.
    Frontend Integration: Provides real-time processing status for documents.
    """
    try:
        document_service = DocumentService(db)
        document = document_service.get_document(document_id, current_user.id)
        
        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document non trouve"
            )
        
        # Calculate progress percentage
        progress = 0
        if document.embeddings_status == EmbeddingStatus.COMPLETED:
            progress = 100
        elif document.embeddings_status == EmbeddingStatus.PROCESSING:
            progress = 50  # Estimate for processing
        elif document.embeddings_status == EmbeddingStatus.PENDING:
            progress = 10
        
        return DocumentStatusResponse(
            document_id=document.id,
            status=document.embeddings_status,
            processed_at=document.processed_at,
            error_message=document.error_message,
            chunks_count=document.chunk_count or 0,
            progress_percentage=progress
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting document status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la recuperation du statut: {str(e)}"
        )


@router.get("/stats/overview")
async def get_documents_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get document statistics overview.
    Frontend Integration: Provides data for documents dashboard/analytics.
    """
    try:
        logger.info(f"Getting document stats for user {current_user.id}")
        
        document_service = DocumentService(db)
        stats = document_service.get_document_stats(current_user.id)
        
        # Add additional stats for frontend
        enhanced_stats = {
            **stats,
            "upload_enabled": True,
            "supported_formats": list(ALLOWED_EXTENSIONS),
            "max_file_size_mb": getattr(settings, 'MAX_FILE_SIZE', 10*1024*1024) // (1024*1024)
        }
        
        return enhanced_stats
        
    except Exception as e:
        logger.exception(f"Error getting document stats: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la recuperation des statistiques: {str(e)}"
        )


@router.get("/categories/list")
async def get_document_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get list of document categories.
    Frontend Integration: Provides category options for document filtering/organization.
    """
    try:
        document_service = DocumentService(db)
        
        # Get unique categories from user's documents
        categories = document_service.get_user_categories(current_user.id)
        
        # Add default categories if none exist
        default_categories = ["general", "faq", "guide", "policy", "technical"]
        
        all_categories = list(set(categories + default_categories))
        
        return {
            "categories": sorted(all_categories),
            "total": len(all_categories)
        }
        
    except Exception as e:
        logger.exception(f"Error getting document categories: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la recuperation des categories: {str(e)}"
        )


# Test endpoint for frontend connection
@router.get("/test")
async def test_documents_endpoint():
    """
    Test endpoint for frontend-backend connection.
    Frontend Integration: Used to verify documents service connectivity.
    """
    return {
        "success": True,
        "message": "Documents service is running",
        "supported_formats": list(ALLOWED_EXTENSIONS),
        "features": [
            "Document upload",
            "PDF/DOCX/TXT processing",
            "Embedding generation", 
            "Category management",
            "Search functionality"
        ],
        "timestamp": datetime.utcnow().isoformat()
    }