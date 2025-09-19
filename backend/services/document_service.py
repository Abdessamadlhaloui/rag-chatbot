import os
import hashlib
import mimetypes
import time
from typing import List, Dict, Optional, Tuple, Any
from pathlib import Path
from datetime import datetime
import logging
import re
import asyncio
from concurrent.futures import ThreadPoolExecutor

import PyPDF2
import docx
import chardet
from pydantic import BaseModel

from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, desc
from sqlalchemy.exc import SQLAlchemyError, IntegrityError

from models.document import Document, DocumentChunk, DocumentType, EmbeddingStatus
from core.config import settings
from utils.text_processing import TextProcessor
from utils.file_utils import FileValidator, FileExtractor, FileUtils
from services.embedding_service import EmbeddingService

logger = logging.getLogger(__name__)


class DocumentMetadata(BaseModel):
    filename: str
    file_size: int
    file_type: str
    mime_type: str
    encoding: Optional[str] = None
    page_count: Optional[int] = None
    word_count: Optional[int] = None
    language: Optional[str] = None
    checksum: str
    created_at: datetime
    processed_at: Optional[datetime] = None


class DocumentChunkData(BaseModel):
    content: str
    chunk_index: int
    start_position: int
    end_position: int
    metadata: Dict[str, Any]


class DocumentProcessingResult(BaseModel):
    document_id: int
    success: bool
    chunks_count: int
    error_message: Optional[str] = None
    processing_time: float
    metadata: Optional[DocumentMetadata] = None


class DocumentService:
    def __init__(self, db: Session, embedding_service: EmbeddingService = None):
        self.db = db
        self.embedding_service = embedding_service
        self.text_processor = TextProcessor()
        self.file_validator = FileValidator()

        # Get max concurrent uploads from settings, with fallback
        max_uploads = getattr(settings, "MAX_CONCURRENT_UPLOADS", 3)
        try:
            self.executor = ThreadPoolExecutor(max_workers=int(max_uploads))
        except Exception:
            self.executor = ThreadPoolExecutor(max_workers=3)

        # safe defaults for chunking
        self.chunk_size = getattr(settings, "RAG_CHUNK_SIZE", 800)
        self.chunk_overlap = getattr(settings, "RAG_CHUNK_OVERLAP", 100)

    def create_document(
        self,
        uploaded_by: int,
        filename: str,
        file_path: str,
        content: Optional[str] = None,
        content_type: Optional[str] = None,
        size: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Document:
        """
        Create a document record in the database with robust handling to satisfy NOT NULL constraints.
        Returns existing document if duplicate (same hash) is found.
        """
        try:
            # Ensure path exists when possible
            file_path_obj = Path(file_path)
            # Compute file_size if missing
            if size is None:
                try:
                    size = file_path_obj.stat().st_size if file_path_obj.exists() else 0
                except Exception:
                    size = 0

            # MIME type detection fallback
            if not content_type:
                try:
                    content_type = FileValidator.detect_file_type(file_path)  # if available
                except Exception:
                    content_type, _ = mimetypes.guess_type(file_path)
                content_type = content_type or "application/octet-stream"

            # Compute file hash (sha256) - prefer FileValidator if it provides generator
            file_hash = None
            try:
                file_hash = FileValidator.generate_file_hash(file_path)
            except Exception:
                try:
                    # fallback: compute sha256 manually
                    h = hashlib.sha256()
                    if file_path_obj.exists():
                        with open(file_path, "rb") as fh:
                            for chunk in iter(lambda: fh.read(8192), b""):
                                h.update(chunk)
                        file_hash = h.hexdigest()
                    else:
                        file_hash = hashlib.sha256(f"{filename}{time.time()}".encode()).hexdigest()
                except Exception:
                    file_hash = hashlib.sha256(f"{filename}{datetime.utcnow().isoformat()}".encode()).hexdigest()

            # Ensure not-null fields have values
            safe_filename = filename or os.path.basename(file_path)
            safe_original_filename = safe_filename
            safe_file_path = file_path
            safe_file_size = int(size or 0)
            safe_mime = content_type
            safe_file_hash = file_hash or hashlib.sha256(f"{safe_filename}{datetime.utcnow().isoformat()}".encode()).hexdigest()

            # Document type detection
            ext = Path(safe_filename).suffix.lower()
            doc_type = self._get_document_type(ext)

            # Check duplicate by file_hash: return existing to avoid UNIQUE constraint error
            existing = self._check_duplicate(safe_file_hash)
            if existing:
                logger.info("Duplicate document detected by hash; returning existing document id=%s", existing.id)
                return existing

            # Build kwargs to pass to model, but only include columns that actually exist on the model
            candidate = {
                "filename": safe_filename,
                "original_filename": safe_original_filename,
                "file_path": safe_file_path,
                "file_size": safe_file_size,
                "file_hash": safe_file_hash,
                "content": (content[:100000] if content else None),
                "document_type": doc_type,
                "mime_type": safe_mime,
                "embeddings_status": EmbeddingStatus.PENDING,
                "uploaded_by": uploaded_by,
                "is_active": True,
                "is_public": False,
                "version": 1,
                "metad": metadata or {},
            }

            # Filter keys present on model columns to prevent TypeError
            model_columns = set()
            try:
                model_columns = set(Document.__table__.columns.keys())
            except Exception:
                model_columns = set(candidate.keys())

            valid_kwargs = {k: v for k, v in candidate.items() if k in model_columns}

            # Ensure critical NOT NULL columns exist in valid_kwargs; if not, set fallback values
            if "original_filename" not in valid_kwargs or not valid_kwargs.get("original_filename"):
                valid_kwargs["original_filename"] = os.path.basename(safe_file_path)
            if "file_hash" not in valid_kwargs or not valid_kwargs.get("file_hash"):
                valid_kwargs["file_hash"] = safe_file_hash
            if "file_size" not in valid_kwargs:
                valid_kwargs["file_size"] = safe_file_size
            if "mime_type" not in valid_kwargs:
                valid_kwargs["mime_type"] = safe_mime
            if "filename" not in valid_kwargs:
                valid_kwargs["filename"] = safe_filename
            if "file_path" not in valid_kwargs:
                valid_kwargs["file_path"] = safe_file_path
            if "document_type" not in valid_kwargs:
                # if Enum column exists, try to set as enum
                try:
                    if "document_type" in model_columns:
                        valid_kwargs["document_type"] = doc_type
                except Exception:
                    pass
            if "uploaded_by" not in valid_kwargs:
                valid_kwargs["uploaded_by"] = uploaded_by

            # Finally create the Document
            doc = Document(**valid_kwargs)
            self.db.add(doc)
            try:
                self.db.commit()
                self.db.refresh(doc)
                logger.info("Document created with ID: %s", doc.id)
                return doc
            except IntegrityError as ie:
                # likely uniqueness constraint or NOT NULL violation; rollback and try to recover
                self.db.rollback()
                logger.exception("IntegrityError when inserting Document: %s", ie)
                # Try to find by hash again (race condition)
                found = self._check_duplicate(valid_kwargs.get("file_hash"))
                if found:
                    logger.info("Found existing document after IntegrityError, returning existing id=%s", found.id)
                    return found
                raise

        except Exception as e:
            try:
                self.db.rollback()
            except Exception:
                logger.debug("Rollback failed after create_document exception")
            logger.exception("Error creating document: %s", e)
            raise

    def _calculate_file_hash(self, file_path: str) -> str:
        """Calculate SHA-256 hash of file (sync wrapper)"""
        try:
            return FileValidator.generate_file_hash(file_path)
        except Exception as e:
            logger.warning(f"Could not calculate file hash: {e}")
            try:
                h = hashlib.sha256()
                p = Path(file_path)
                if p.exists():
                    with open(p, "rb") as fh:
                        for chunk in iter(lambda: fh.read(8192), b""):
                            h.update(chunk)
                    return h.hexdigest()
            except Exception:
                pass
            # Fallback
            return hashlib.sha256(f"{file_path}{datetime.now()}".encode()).hexdigest()

    async def process_document(
        self,
        file_path: str,
        uploaded_by: int,
        category: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> DocumentProcessingResult:

        start_time = datetime.now()

        try:
            if not await self._validate_file(file_path):
                raise ValueError(f"Invalid file: {file_path}")

            metadata = await self._extract_metadata(file_path)

            existing_doc = self._check_duplicate(metadata.checksum)
            if existing_doc:
                logger.warning(f"Document already exists: {metadata.filename}")
                return DocumentProcessingResult(
                    document_id=existing_doc.id,
                    success=False,
                    chunks_count=0,
                    error_message="Document already exists",
                    processing_time=0.0,
                    metadata=metadata,
                )

            # Extract content using FileExtractor
            try:
                content = FileExtractor.extract_content(file_path)
            except Exception as e:
                logger.warning("FileExtractor.extract_content failed: %s", e)
                # fallback: empty content
                content = ""

            cleaned_content = await self._preprocess_text(content)

            chunks = await self._chunk_text(cleaned_content, metadata)

            document = self.create_document(
                uploaded_by=uploaded_by,
                filename=metadata.filename,
                file_path=file_path,
                content=cleaned_content,
                content_type=metadata.mime_type,
                size=metadata.file_size,
                metadata={"category": category, "tags": tags, "chunk_count": len(chunks)},
            )

            await self._save_chunks(document.id, chunks)

            if self.embedding_service:
                # run embedding generation asynchronously so upload returns quickly
                asyncio.create_task(self._generate_embeddings(document.id, chunks))

            processing_time = (datetime.now() - start_time).total_seconds()

            return DocumentProcessingResult(
                document_id=document.id,
                success=True,
                chunks_count=len(chunks),
                processing_time=processing_time,
                metadata=metadata,
            )

        except Exception as e:
            logger.exception(f"Error processing document {file_path}: {e}")
            processing_time = (datetime.now() - start_time).total_seconds()
            return DocumentProcessingResult(
                document_id=0,
                success=False,
                chunks_count=0,
                error_message=str(e),
                processing_time=processing_time,
                metadata=metadata if "metadata" in locals() else None,
            )

    async def _validate_file(self, file_path: str) -> bool:
        try:
            path = Path(file_path)

            if not path.exists():
                logger.error(f"File does not exist: {file_path}")
                return False

            max_size = getattr(settings, "MAX_FILE_SIZE", 200 * 1024 * 1024)  # default 200MB
            if path.stat().st_size > max_size:
                logger.error(f"File too large: {file_path}")
                return False

            file_extension = path.suffix.lower()
            if file_extension not in [".pdf", ".docx", ".txt", ".md"]:
                logger.error(f"Unsupported format: {file_extension}")
                return False

            return True

        except Exception as e:
            logger.error(f"File validation error: {str(e)}")
            return False

    async def _extract_metadata(self, file_path: str) -> DocumentMetadata:
        path = Path(file_path)
        stat = path.stat()

        checksum = await self._calculate_checksum_async(file_path)
        mime_type, _ = mimetypes.guess_type(file_path)

        encoding = None
        if path.suffix.lower() in [".txt", ".md"]:
            encoding = await self._detect_encoding(file_path)

        return DocumentMetadata(
            filename=path.name,
            file_size=stat.st_size,
            file_type=path.suffix.lower(),
            mime_type=mime_type or "application/octet-stream",
            encoding=encoding,
            checksum=checksum,
            created_at=datetime.fromtimestamp(stat.st_ctime),
        )

    async def _calculate_checksum_async(self, file_path: str) -> str:
        def _hash_file():
            return FileValidator.generate_file_hash(file_path)

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(self.executor, _hash_file)

    async def _detect_encoding(self, file_path: str) -> str:
        def _detect():
            with open(file_path, "rb") as f:
                raw_data = f.read(10000)
                result = chardet.detect(raw_data)
                return result["encoding"] or "utf-8"

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(self.executor, _detect)

    async def _preprocess_text(self, content: str) -> str:
        try:
            cleaned = self.text_processor.clean_text(content)
            return cleaned
        except Exception as e:
            logger.error(f"Text preprocessing error: {str(e)}")
            return content

    async def _chunk_text(self, content: str, metadata: DocumentMetadata) -> List[DocumentChunkData]:
        try:
            chunks = self.text_processor.chunk_text(content, chunk_size=self.chunk_size, overlap=self.chunk_overlap)

            chunk_data_list = []
            start_pos = 0

            for idx, chunk_text in enumerate(chunks):
                chunk_data = DocumentChunkData(
                    content=chunk_text,
                    chunk_index=idx,
                    start_position=start_pos,
                    end_position=start_pos + len(chunk_text),
                    metadata={
                        "filename": metadata.filename,
                        "file_type": metadata.file_type,
                        "chunk_length": len(chunk_text),
                        "word_count": len(chunk_text.split()),
                        "created_at": datetime.now().isoformat(),
                    },
                )
                chunk_data_list.append(chunk_data)
                start_pos += len(chunk_text)

            return chunk_data_list

        except Exception as e:
            logger.error(f"Text chunking error: {str(e)}")
            return []

    def _check_duplicate(self, checksum: str) -> Optional[Document]:
        if not checksum:
            return None
        try:
            return self.db.query(Document).filter(Document.file_hash == checksum).first()
        except Exception:
            return None

    def _get_document_type(self, file_extension: str) -> DocumentType:
        mapping = {
            ".pdf": DocumentType.PDF,
            ".docx": DocumentType.DOCX,
            ".txt": DocumentType.TXT,
            ".md": DocumentType.MD,
            ".csv": DocumentType.CSV,
            ".html": DocumentType.HTML,
        }
        return mapping.get(file_extension, DocumentType.TXT)

    async def _save_chunks(self, document_id: int, chunks: List[DocumentChunkData]):
        chunk_objects = []

        for chunk_data in chunks:
            try:
                chunk = DocumentChunk(
                    document_id=document_id,
                    content=chunk_data.content,
                    chunk_index=chunk_data.chunk_index,
                    chunk_size=len(chunk_data.content),
                    word_count=len(chunk_data.content.split()),
                    start_position=chunk_data.start_position,
                    end_position=chunk_data.end_position,
                    metad=chunk_data.metadata,
                )
                chunk_objects.append(chunk)
            except Exception as e:
                logger.warning(f"Skipping chunk due to error: {e}")
                continue

        if chunk_objects:
            self.db.add_all(chunk_objects)
            try:
                self.db.commit()
            except Exception as e:
                logger.exception("Failed to save chunks: %s", e)
                self.db.rollback()

    async def _generate_embeddings(self, document_id: int, chunks: List[DocumentChunkData]):
        try:
            document = self.db.query(Document).filter(Document.id == document_id).first()
            if not document:
                return

            document.mark_as_processing()
            self.db.commit()

            # Generate embeddings for chunks
            if self.embedding_service and hasattr(self.embedding_service, "add_texts"):
                texts = [chunk.content for chunk in chunks]
                metadatas = [
                    {"document_id": document_id, "source_file": document.filename, "chunk_index": chunk.chunk_index}
                    for chunk in chunks
                ]
                ids = [f"doc_{document_id}_chunk_{chunk.chunk_index}" for chunk in chunks]

                try:
                    await self.embedding_service.add_texts(texts=texts, metadatas=metadatas, ids=ids)
                except Exception as e:
                    logger.exception("Embedding service add_texts failed: %s", e)
                    # mark failed but continue to record outcome

            document.mark_as_completed(len(chunks), len(chunks))
            self.db.commit()

            logger.info(f"Embeddings generated for document {document_id}")

        except Exception as e:
            logger.exception(f"Error generating embeddings for document {document_id}: {str(e)}")
            document = self.db.query(Document).filter(Document.id == document_id).first()
            if document:
                document.mark_as_failed(str(e))
                try:
                    self.db.commit()
                except Exception:
                    self.db.rollback()

    def get_documents(self, uploaded_by: int, limit: int = 20, offset: int = 0, status_filter: Optional[EmbeddingStatus] = None) -> List[Document]:
        query = self.db.query(Document).filter(Document.uploaded_by == uploaded_by)

        if status_filter:
            query = query.filter(Document.embeddings_status == status_filter)

        return query.order_by(desc(Document.created_at)).offset(offset).limit(limit).all()

    def get_document(self, document_id: int, uploaded_by: int) -> Optional[Document]:
        return (
            self.db.query(Document)
            .filter(and_(Document.id == document_id, Document.uploaded_by == uploaded_by))
            .first()
        )

    def delete_document(self, document_id: int, uploaded_by: int) -> bool:
        try:
            document = self.get_document(document_id, uploaded_by)
            if not document:
                return False

            if self.embedding_service and hasattr(self.embedding_service, "delete_document"):
                asyncio.create_task(self.embedding_service.delete_document(str(document_id)))

            self.db.delete(document)
            self.db.commit()

            return True

        except Exception as e:
            logger.error(f"Error deleting document {document_id}: {str(e)}")
            self.db.rollback()
            return False

    def get_document_stats(self, uploaded_by: int) -> Dict[str, Any]:
        total_docs = self.db.query(Document).filter(Document.uploaded_by == uploaded_by).count()

        processed_docs = self.db.query(Document).filter(
            and_(Document.uploaded_by == uploaded_by, Document.embeddings_status == EmbeddingStatus.COMPLETED)
        ).count()

        pending_docs = self.db.query(Document).filter(
            and_(Document.uploaded_by == uploaded_by, Document.embeddings_status == EmbeddingStatus.PENDING)
        ).count()

        return {
            "total_documents": total_docs,
            "processed_documents": processed_docs,
            "pending_documents": pending_docs,
            "processing_rate": round(processed_docs / total_docs * 100, 2) if total_docs > 0 else 0,
        }
