import mimetypes
import hashlib
import logging
from pathlib import Path
from typing import List, Dict, Any, Union, Optional
from datetime import datetime
import chardet
import os
import asyncio
from concurrent.futures import ThreadPoolExecutor

import PyPDF2
import docx
import csv 
import json
from fastapi import UploadFile

logger = logging.getLogger(__name__)


class FileValidationError(Exception):
    """Custom exception for file validation errors"""
    pass


class FileExtractionError(Exception):
    """Custom exception for file extraction errors"""
    pass


class FileValidator:
    """Enhanced file validator with comprehensive checks"""
    
    SUPPORTED_FORMATS = {
        'pdf': ['application/pdf'],
        'docx': [
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            'application/msword'
        ],
        'txt': ['text/plain'],
        'md': ['text/markdown', 'text/x-markdown'],
        'csv': ['text/csv', 'application/csv']
    }
    
    MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB default
    
    DANGEROUS_EXTENSIONS = {
        '.exe', '.bat', '.cmd', '.com', '.pif', '.scr', '.vbs', '.js', '.jar',
        '.sh', '.php', '.asp', '.aspx', '.jsp', '.py', '.pl', '.rb', '.msi',
        '.dll', '.dmg', '.pkg', '.deb', '.rpm'
    }
    
    # Magic bytes for file type detection
    MAGIC_BYTES = {
        b'%PDF': 'pdf',
        b'PK\x03\x04': 'docx',  # ZIP-based formats (includes docx)
        b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1': 'doc',  # Old MS Office format
    }

    @classmethod
    def validate_file_format(cls, file: UploadFile) -> bool:
        """
        Validate file format with enhanced security checks.
        """
        try:
            if not file.filename:
                raise FileValidationError("No filename provided")
            
            file_extension = Path(file.filename).suffix.lower()
            
            # Check if extension is supported
            if file_extension.lstrip('.') not in cls.SUPPORTED_FORMATS:
                raise FileValidationError(f"Unsupported file format: {file_extension}")
            
            # Security check for dangerous extensions
            if file_extension in cls.DANGEROUS_EXTENSIONS:
                raise FileValidationError(f"Dangerous file extension detected: {file_extension}")
            
            # Validate MIME type if available
            if hasattr(file, 'content_type') and file.content_type:
                cls._validate_mime_type(file.content_type, file_extension)
            
            return True
            
        except Exception as e:
            logger.error(f"File format validation error for {file.filename}: {e}")
            raise FileValidationError(f"Validation error: {str(e)}")

    @classmethod
    def _validate_mime_type(cls, mime_type: str, extension: str) -> bool:
        """
        Validate that MIME type matches file extension.
        """
        ext_key = extension.lstrip('.')
        if ext_key in cls.SUPPORTED_FORMATS:
            expected_mimes = cls.SUPPORTED_FORMATS[ext_key]
            if mime_type not in expected_mimes:
                logger.warning(f"MIME type mismatch: got {mime_type}, expected one of {expected_mimes}")
                # Don't fail validation, just log warning as browsers can send different MIME types
        return True

    @classmethod
    async def validate_file_size(cls, file: UploadFile, max_size: Optional[int] = None) -> bool:
        """
        Validate file size asynchronously.
        """
        max_allowed = max_size or cls.MAX_FILE_SIZE
        
        try:
            # Get current position
            current_pos = file.file.tell()
            
            # Seek to end to get size
            file.file.seek(0, 2)
            file_size = file.file.tell()
            
            # Reset position
            file.file.seek(current_pos)
            
            if file_size > max_allowed:
                raise FileValidationError(
                    f"File too large: {file_size} bytes (max: {max_allowed} bytes)"
                )
            
            if file_size == 0:
                raise FileValidationError("Empty file detected")
            
            logger.info(f"File size validation passed: {file_size} bytes")
            return True
            
        except Exception as e:
            logger.error(f"File size validation error: {e}")
            raise FileValidationError(f"Size validation error: {str(e)}")

    @classmethod
    def detect_file_type(cls, file_path: Union[str, Path]) -> str:
        """
        Enhanced file type detection using multiple methods.
        """
        try:
            file_path = Path(file_path)
            
            # Method 1: Check magic bytes
            try:
                with open(file_path, 'rb') as f:
                    header = f.read(8)
                    for magic, file_type in cls.MAGIC_BYTES.items():
                        if header.startswith(magic):
                            logger.debug(f"File type detected by magic bytes: {file_type}")
                            return f"application/{file_type}" if file_type != 'txt' else 'text/plain'
            except Exception as e:
                logger.debug(f"Magic bytes detection failed: {e}")
            
            # Method 2: Use mimetypes library
            mime_type, _ = mimetypes.guess_type(str(file_path))
            if mime_type:
                logger.debug(f"File type detected by mimetypes: {mime_type}")
                return mime_type
            
            # Method 3: Fallback based on extension
            ext = file_path.suffix.lower()
            fallback_types = {
                '.pdf': 'application/pdf',
                '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                '.txt': 'text/plain',
                '.md': 'text/markdown',
                '.csv': 'text/csv'
            }
            
            return fallback_types.get(ext, 'application/octet-stream')
            
        except Exception as e:
            logger.warning(f"File type detection failed for {file_path}: {e}")
            return 'application/octet-stream'

    @classmethod
    def generate_file_hash(cls, file_path: Union[str, Path]) -> str:
        """
        Generate SHA-256 hash of file for duplicate detection.
        """
        try:
            hash_sha256 = hashlib.sha256()
            
            with open(file_path, 'rb') as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    hash_sha256.update(chunk)
            
            return hash_sha256.hexdigest()
            
        except Exception as e:
            logger.error(f"Hash generation failed for {file_path}: {e}")
            raise FileValidationError(f"Hash generation error: {str(e)}")

    @classmethod
    def is_text_file(cls, file_path: Union[str, Path]) -> bool:
        """
        Check if file contains readable text.
        """
        try:
            with open(file_path, 'rb') as f:
                sample = f.read(1024)
                if not sample:
                    return False
                
                result = chardet.detect(sample)
                return result['encoding'] is not None and result['confidence'] > 0.5
                
        except Exception as e:
            logger.debug(f"Text detection failed for {file_path}: {e}")
            return False

    @classmethod
    async def validate_file_content(cls, file_path: Union[str, Path]) -> Dict[str, Any]:
        """
        Comprehensive file content validation.
        """
        try:
            file_path = Path(file_path)
            validation_results = {
                'is_valid': True,
                'file_type': cls.detect_file_type(file_path),
                'is_text': cls.is_text_file(file_path),
                'size': file_path.stat().st_size,
                'hash': cls.generate_file_hash(file_path),
                'issues': [],
                'warnings': []
            }
            
            # Check if file is corrupted by trying to read it
            try:
                if file_path.suffix.lower() == '.pdf':
                    with open(file_path, 'rb') as f:
                        PyPDF2.PdfReader(f)
                elif file_path.suffix.lower() == '.docx':
                    docx.Document(file_path)
                elif file_path.suffix.lower() in ['.txt', '.md']:
                    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                        f.read(100)  # Read first 100 chars to test
                        
            except Exception as e:
                validation_results['issues'].append(f"File appears corrupted: {str(e)}")
                validation_results['is_valid'] = False
            
            return validation_results
            
        except Exception as e:
            logger.error(f"Content validation failed for {file_path}: {e}")
            return {
                'is_valid': False,
                'issues': [f"Validation failed: {str(e)}"]
            }


class FileExtractor:
    """Enhanced file content extractor with better error handling"""
    
    @staticmethod
    def extract_pdf(file_path: Union[str, Path]) -> str:
        """
        Extract text from PDF with improved error handling and metadata.
        """
        text_content = []
        metadata = {}
        
        try:
            with open(file_path, 'rb') as file:
                reader = PyPDF2.PdfReader(file)
                
                # Extract metadata
                if reader.metadata:
                    metadata = {
                        'title': reader.metadata.get('/Title', ''),
                        'author': reader.metadata.get('/Author', ''),
                        'creator': reader.metadata.get('/Creator', ''),
                        'pages': len(reader.pages)
                    }
                
                # Extract text from each page
                for page_num, page in enumerate(reader.pages, 1):
                    try:
                        page_text = page.extract_text()
                        if page_text and page_text.strip():
                            # Add page marker for better chunking
                            text_content.append(f"[Page {page_num}]\n{page_text.strip()}")
                        else:
                            logger.warning(f"No text extracted from page {page_num}")
                            
                    except Exception as page_error:
                        logger.warning(f"Error extracting page {page_num}: {page_error}")
                        continue
                
                if not text_content:
                    logger.warning(f"No text content extracted from PDF: {file_path}")
                    return ""
                
                full_text = "\n\n".join(text_content)
                logger.info(f"PDF extraction successful: {len(full_text)} characters from {len(reader.pages)} pages")
                return full_text
                
        except Exception as e:
            logger.error(f"PDF extraction failed for {file_path}: {e}")
            raise FileExtractionError(f"PDF extraction error: {str(e)}")
    
    @staticmethod
    def extract_docx(file_path: Union[str, Path]) -> str:
        """
        Extract text from DOCX with table support and improved formatting.
        """
        try:
            doc = docx.Document(file_path)
            content_parts = []
            
            # Extract paragraphs
            for paragraph in doc.paragraphs:
                text = paragraph.text.strip()
                if text:
                    content_parts.append(text)
            
            # Extract tables
            for table_num, table in enumerate(doc.tables, 1):
                table_content = [f"[Table {table_num}]"]
                
                for row_num, row in enumerate(table.rows):
                    row_cells = []
                    for cell in row.cells:
                        cell_text = cell.text.strip()
                        if cell_text:
                            row_cells.append(cell_text)
                    
                    if row_cells:
                        if row_num == 0:  # Header row
                            table_content.append(" | ".join(row_cells))
                            table_content.append("-" * len(" | ".join(row_cells)))  # Separator
                        else:
                            table_content.append(" | ".join(row_cells))
                
                if len(table_content) > 1:  # More than just the table marker
                    content_parts.extend(table_content)
            
            full_text = "\n\n".join(content_parts)
            logger.info(f"DOCX extraction successful: {len(full_text)} characters")
            return full_text
            
        except Exception as e:
            logger.error(f"DOCX extraction failed for {file_path}: {e}")
            raise FileExtractionError(f"DOCX extraction error: {str(e)}")
    
    @staticmethod
    def extract_txt(file_path: Union[str, Path], encoding: Optional[str] = None) -> str:
        """
        Extract text with automatic encoding detection and fallback.
        """
        try:
            file_path = Path(file_path)
            
            # Use provided encoding first
            if encoding:
                try:
                    with open(file_path, 'r', encoding=encoding) as f:
                        content = f.read()
                        logger.info(f"Text extraction successful with {encoding} encoding")
                        return content
                except UnicodeDecodeError:
                    logger.warning(f"Provided encoding {encoding} failed, trying auto-detection")
            
            # Auto-detect encoding
            with open(file_path, 'rb') as f:
                raw_data = f.read()
                if not raw_data:
                    return ""
                
                detection_result = chardet.detect(raw_data)
                detected_encoding = detection_result['encoding']
                confidence = detection_result['confidence']
                
                logger.info(f"Detected encoding: {detected_encoding} (confidence: {confidence:.2f})")
            
            # Try detected encoding
            if detected_encoding and confidence > 0.5:
                try:
                    content = raw_data.decode(detected_encoding)
                    logger.info(f"Text extraction successful with detected encoding: {detected_encoding}")
                    return content
                except UnicodeDecodeError:
                    logger.warning(f"Detected encoding {detected_encoding} failed")
            
            # Fallback encodings
            fallback_encodings = ['utf-8', 'latin-1', 'cp1252', 'iso-8859-1']
            
            for fallback_encoding in fallback_encodings:
                try:
                    content = raw_data.decode(fallback_encoding, errors='ignore')
                    logger.info(f"Text extraction successful with fallback encoding: {fallback_encoding}")
                    return content
                except Exception:
                    continue
            
            # Last resort: decode with errors ignored
            content = raw_data.decode('utf-8', errors='ignore')
            logger.warning("Used UTF-8 with error ignoring as last resort")
            return content
                
        except Exception as e:
            logger.error(f"Text extraction failed for {file_path}: {e}")
            raise FileExtractionError(f"Text extraction error: {str(e)}")
    
    @staticmethod
    def extract_md(file_path: Union[str, Path]) -> str:
        """
        Extract text from Markdown with basic formatting cleanup.
        """
        try:
            content = FileExtractor.extract_txt(file_path)
            
            if not content:
                return ""
            
            # Basic Markdown cleanup while preserving structure
            import re
            
            # Remove/simplify markdown syntax
            content = re.sub(r'^#{1,6}\s*', '', content, flags=re.MULTILINE)  # Headers
            content = re.sub(r'\*{1,2}([^*]+)\*{1,2}', r'\1', content)  # Bold/italic
            content = re.sub(r'`([^`]+)`', r'\1', content)  # Inline code
            content = re.sub(r'```[^`]*```', '', content, flags=re.DOTALL)  # Code blocks
            content = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', content)  # Links
            content = re.sub(r'!\[([^\]]*)\]\([^)]+\)', r'[Image: \1]', content)  # Images
            
            # Clean up excessive whitespace
            content = re.sub(r'\n\s*\n\s*\n+', '\n\n', content)
            
            logger.info(f"Markdown extraction successful: {len(content)} characters")
            return content.strip()
            
        except Exception as e:
            logger.error(f"Markdown extraction failed for {file_path}: {e}")
            raise FileExtractionError(f"Markdown extraction error: {str(e)}")
    
    @staticmethod
    def extract_csv(file_path: Union[str, Path]) -> str:
        """
        Extract text from CSV files in a readable format.
        """
        try:
            content_parts = []
            
            # Try different encodings and delimiters
            encodings = ['utf-8', 'latin-1', 'cp1252']
            delimiters = [',', ';', '\t', '|']
            
            for encoding in encodings:
                for delimiter in delimiters:
                    try:
                        with open(file_path, 'r', encoding=encoding, newline='') as f:
                            # Test if this combination works
                            sample = f.read(1024)
                            f.seek(0)
                            
                            if delimiter in sample:
                                reader = csv.DictReader(f, delimiter=delimiter)
                                rows = list(reader)
                                
                                if rows and len(rows) > 0:
                                    # Format as readable text
                                    headers = list(rows[0].keys())
                                    content_parts.append(f"CSV Data with {len(rows)} rows:")
                                    content_parts.append("Headers: " + " | ".join(headers))
                                    content_parts.append("-" * 50)
                                    
                                    # Add sample rows (max 10)
                                    for i, row in enumerate(rows[:10]):
                                        row_text = " | ".join(str(row.get(header, '')) for header in headers)
                                        content_parts.append(f"Row {i+1}: {row_text}")
                                    
                                    if len(rows) > 10:
                                        content_parts.append(f"... and {len(rows) - 10} more rows")
                                    
                                    full_text = "\n".join(content_parts)
                                    logger.info(f"CSV extraction successful: {len(rows)} rows with encoding {encoding}")
                                    return full_text
                                    
                    except Exception as e:
                        logger.debug(f"CSV extraction attempt failed (encoding: {encoding}, delimiter: {delimiter}): {e}")
                        continue
            
            # Fallback: treat as plain text
            logger.warning("CSV parsing failed, falling back to plain text extraction")
            return FileExtractor.extract_txt(file_path)
            
        except Exception as e:
            logger.error(f"CSV extraction failed for {file_path}: {e}")
            raise FileExtractionError(f"CSV extraction error: {str(e)}")
    
    @staticmethod
    def extract_content(file_path: Union[str, Path]) -> str:
        """
        Main extraction method that routes to appropriate extractor.
        """
        try:
            file_path = Path(file_path)
            
            if not file_path.exists():
                raise FileNotFoundError(f"File not found: {file_path}")
            
            extension = file_path.suffix.lower()
            
            # Map extensions to extractors
            extractors = {
                '.pdf': FileExtractor.extract_pdf,
                '.docx': FileExtractor.extract_docx,
                '.txt': FileExtractor.extract_txt,
                '.md': FileExtractor.extract_md,
                '.csv': FileExtractor.extract_csv,
            }
            
            if extension not in extractors:
                raise FileExtractionError(f"Unsupported file type: {extension}")
            
            logger.info(f"Starting extraction for {file_path} (type: {extension})")
            
            # Extract content
            content = extractors[extension](file_path)
            
            if not content or not content.strip():
                logger.warning(f"No content extracted from {file_path}")
                return ""
            
            # Basic content validation and cleanup
            content = content.strip()
            
            # Log extraction statistics
            logger.info(f"Extraction completed: {len(content)} characters, {len(content.split())} words")
            
            return content
            
        except Exception as e:
            logger.error(f"Content extraction failed for {file_path}: {e}")
            raise FileExtractionError(f"Extraction failed: {str(e)}")


class FileUtils:
    """Enhanced file utilities with async support and better error handling"""
    
    @staticmethod
    async def save_upload_file(file: UploadFile, destination: Union[str, Path]) -> Path:
        """
        Save uploaded file asynchronously with validation.
        """
        try:
            destination = Path(destination)
            
            # Ensure directory exists
            destination.parent.mkdir(parents=True, exist_ok=True)
            
            # Validate file before saving
            await FileValidator.validate_file_size(file)
            FileValidator.validate_file_format(file)
            
            # Read file content
            await file.seek(0)  # Ensure we're at the beginning
            content = await file.read()
            
            # Save to disk
            with open(destination, 'wb') as f:
                f.write(content)
            
            # Reset file pointer for potential reuse
            await file.seek(0)
            
            logger.info(f"File saved successfully: {destination} ({len(content)} bytes)")
            return destination
            
        except Exception as e:
            logger.error(f"Failed to save upload file {file.filename}: {e}")
            raise FileValidationError(f"Save error: {str(e)}")
    
    @staticmethod
    async def get_file_info(file_path: Union[str, Path]) -> Dict[str, Any]:
        """
        Get comprehensive file information asynchronously.
        """
        try:
            file_path = Path(file_path)
            
            if not file_path.exists():
                return {'error': f'File not found: {file_path}'}
            
            stat = file_path.stat()
            
            # Basic file info
            file_info = {
                'name': file_path.name,
                'stem': file_path.stem,
                'size': stat.st_size,
                'size_human': FileUtils.format_file_size(stat.st_size),
                'extension': file_path.suffix.lower(),
                'mime_type': FileValidator.detect_file_type(file_path),
                'created_at': datetime.fromtimestamp(stat.st_ctime),
                'modified_at': datetime.fromtimestamp(stat.st_mtime),
                'accessed_at': datetime.fromtimestamp(stat.st_atime),
                'is_text': FileValidator.is_text_file(file_path),
            }
            
            # Generate hash in thread pool to avoid blocking
            loop = asyncio.get_event_loop()
            with ThreadPoolExecutor(max_workers=1) as executor:
                file_info['hash'] = await loop.run_in_executor(
                    executor, FileValidator.generate_file_hash, file_path
                )
            
            # Check if format is supported
            ext_key = file_path.suffix.lower().lstrip('.')
            file_info['is_supported'] = ext_key in FileValidator.SUPPORTED_FORMATS
            
            # Additional validation
            validation = await FileValidator.validate_file_content(file_path)
            file_info.update(validation)
            
            return file_info
            
        except Exception as e:
            logger.error(f"Error getting file info for {file_path}: {e}")
            return {'error': f'Info extraction failed: {str(e)}'}

    @staticmethod
    def format_file_size(size_bytes: int) -> str:
        """
        Format file size in human-readable format.
        """
        if size_bytes == 0:
            return "0 B"
        
        for unit in ['B', 'KB', 'MB', 'GB', 'TB', 'PB']:
            if size_bytes < 1024.0:
                return f"{size_bytes:.1f} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.1f} EB"
    
    @staticmethod
    def clean_filename(filename: str) -> str:
        """
        Clean filename by removing dangerous characters.
        """
        import re
        
        # Remove path separators and dangerous characters
        filename = re.sub(r'[<>:"/\\|?*]', '', filename)
        
        # Replace spaces and multiple hyphens with single hyphen
        filename = re.sub(r'[-\s]+', '-', filename)
        
        # Remove control characters
        filename = re.sub(r'[\x00-\x1f\x7f]', '', filename)
        
        # Trim and remove leading/trailing dots and hyphens
        filename = filename.strip('.-')
        
        # Ensure filename is not empty
        if not filename:
            filename = "unnamed_file"
        
        # Limit length
        if len(filename) > 200:
            name, ext = os.path.splitext(filename)
            max_name_len = 200 - len(ext)
            filename = name[:max_name_len] + ext
        
        return filename
    
    @staticmethod
    def generate_unique_filename(original_filename: str, directory: Union[str, Path], 
                               add_timestamp: bool = True) -> str:
        """
        Generate unique filename with enhanced collision handling.
        """
        directory = Path(directory)
        original_path = Path(original_filename)
        
        # Clean the base name
        clean_base = FileUtils.clean_filename(original_path.stem)
        extension = original_path.suffix.lower()
        
        if add_timestamp:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            base_filename = f"{timestamp}_{clean_base}{extension}"
        else:
            base_filename = f"{clean_base}{extension}"
        
        # Check for collisions and add counter if needed
        unique_filename = base_filename
        counter = 1
        
        while (directory / unique_filename).exists():
            if add_timestamp:
                unique_filename = f"{timestamp}_{clean_base}_{counter:03d}{extension}"
            else:
                unique_filename = f"{clean_base}_{counter:03d}{extension}"
            counter += 1
            
            # Prevent infinite loop
            if counter > 999:
                import uuid
                unique_id = str(uuid.uuid4())[:8]
                unique_filename = f"{clean_base}_{unique_id}{extension}"
                break
        
        return unique_filename
    
    @staticmethod
    async def delete_file_safe(file_path: Union[str, Path]) -> bool:
        """
        Safely delete file with error handling.
        """
        try:
            file_path = Path(file_path)
            
            if not file_path.exists():
                logger.info(f"File already doesn't exist: {file_path}")
                return True
            
            # Check if file is in use (Windows)
            try:
                file_path.rename(file_path)
            except OSError:
                logger.warning(f"File may be in use: {file_path}")
                return False
            
            # Delete the file
            file_path.unlink()
            logger.info(f"File deleted successfully: {file_path}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to delete file {file_path}: {e}")
            return False
    
    @staticmethod
    async def create_backup(file_path: Union[str, Path], backup_dir: Optional[Union[str, Path]] = None) -> Optional[Path]:
        """
        Create backup of file with timestamp.
        """
        try:
            file_path = Path(file_path)
            
            if not file_path.exists():
                logger.warning(f"Cannot backup non-existent file: {file_path}")
                return None
            
            # Determine backup directory
            if backup_dir:
                backup_directory = Path(backup_dir)
            else:
                backup_directory = file_path.parent / "backups"
            
            backup_directory.mkdir(parents=True, exist_ok=True)
            
            # Generate backup filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_name = f"{file_path.stem}_backup_{timestamp}{file_path.suffix}"
            backup_path = backup_directory / backup_name
            
            # Copy file
            import shutil
            loop = asyncio.get_event_loop()
            with ThreadPoolExecutor(max_workers=1) as executor:
                await loop.run_in_executor(executor, shutil.copy2, file_path, backup_path)
            
            logger.info(f"Backup created: {backup_path}")
            return backup_path
            
        except Exception as e:
            logger.error(f"Backup creation failed for {file_path}: {e}")
            return None
    
    @staticmethod
    def get_file_stats(directory: Union[str, Path]) -> Dict[str, Any]:
        """
        Get statistics about files in a directory.
        """
        try:
            directory = Path(directory)
            
            if not directory.exists() or not directory.is_dir():
                return {'error': 'Directory not found or not a directory'}
            
            stats = {
                'total_files': 0,
                'total_size': 0,
                'file_types': {},
                'largest_file': None,
                'oldest_file': None,
                'newest_file': None,
            }
            
            oldest_time = float('inf')
            newest_time = 0
            largest_size = 0
            
            for file_path in directory.rglob('*'):
                if file_path.is_file():
                    try:
                        file_stat = file_path.stat()
                        file_size = file_stat.st_size
                        file_mtime = file_stat.st_mtime
                        
                        stats['total_files'] += 1
                        stats['total_size'] += file_size
                        
                        # Track file types
                        ext = file_path.suffix.lower()
                        stats['file_types'][ext] = stats['file_types'].get(ext, 0) + 1
                        
                        # Track largest file
                        if file_size > largest_size:
                            largest_size = file_size
                            stats['largest_file'] = {
                                'path': str(file_path),
                                'size': file_size,
                                'size_human': FileUtils.format_file_size(file_size)
                            }
                        
                        # Track oldest file
                        if file_mtime < oldest_time:
                            oldest_time = file_mtime
                            stats['oldest_file'] = {
                                'path': str(file_path),
                                'modified': datetime.fromtimestamp(file_mtime)
                            }
                        
                        # Track newest file
                        if file_mtime > newest_time:
                            newest_time = file_mtime
                            stats['newest_file'] = {
                                'path': str(file_path),
                                'modified': datetime.fromtimestamp(file_mtime)
                            }
                            
                    except Exception as file_error:
                        logger.debug(f"Error processing file {file_path}: {file_error}")
                        continue
            
            stats['total_size_human'] = FileUtils.format_file_size(stats['total_size'])
            return stats
            
        except Exception as e:
            logger.error(f"Error getting directory stats for {directory}: {e}")
            return {'error': f'Stats calculation failed: {str(e)}'}


# Convenience functions for backward compatibility and ease of use
async def validate_uploaded_file(file: UploadFile, max_size: Optional[int] = None) -> bool:
    """
    Comprehensive file validation.
    """
    try:
        FileValidator.validate_file_format(file)
        await FileValidator.validate_file_size(file, max_size)
        return True
    except FileValidationError as e:
        logger.error(f"File validation failed: {e}")
        raise


async def process_uploaded_file(file: UploadFile, 
                              save_directory: Union[str, Path],
                              extract_content: bool = True) -> Dict[str, Any]:
    """
    Process uploaded file with comprehensive validation and extraction.
    """
    try:
        # Validate file
        await validate_uploaded_file(file)
        
        save_directory = Path(save_directory)
        save_directory.mkdir(parents=True, exist_ok=True)
        
        # Generate unique filename
        filename = FileUtils.generate_unique_filename(file.filename, save_directory)
        file_path = save_directory / filename
        
        # Save file
        await FileUtils.save_upload_file(file, file_path)
        
        # Get file info
        file_info = await FileUtils.get_file_info(file_path)
        file_info.update({
            'original_filename': file.filename,
            'saved_filename': filename,
            'saved_path': str(file_path),
            'processed_at': datetime.now()
        })
        
        # Extract content if requested
        if extract_content:
            try:
                content = FileExtractor.extract_content(file_path)
                file_info.update({
                    'content': content,
                    'content_length': len(content),
                    'word_count': len(content.split()) if content else 0,
                    'extraction_successful': bool(content)
                })
            except Exception as extraction_error:
                logger.warning(f"Content extraction failed for {file.filename}: {extraction_error}")
                file_info.update({
                    'content': '',
                    'content_length': 0,
                    'word_count': 0,
                    'extraction_successful': False,
                    'extraction_error': str(extraction_error)
                })
        
        logger.info(f"File processed successfully: {file.filename} -> {filename}")
        return file_info
        
    except Exception as e:
        logger.error(f"File processing failed for {file.filename}: {e}")
        raise FileValidationError(f"Processing failed: {str(e)}")


def get_file_content(file_path: Union[str, Path]) -> str:
    """
    Simple function to get file content - matches the expected interface.
    """
    try:
        return FileExtractor.extract_content(file_path)
    except Exception as e:
        logger.error(f"Failed to get content from {file_path}: {e}")
        return ""


def extract_text_from_file(file_path: Union[str, Path]) -> str:
    """
    Alias for get_file_content for backward compatibility.
    This function is referenced in text_processing.py
    """
    return get_file_content(file_path)


# -----------------------------------------------------------------------------
# Exported chunking function for compatibility with other modules
# -----------------------------------------------------------------------------
def chunk_text(text: str, chunk_size: int = 800, overlap: int = 100) -> List[str]:
    """
    Simple deterministic chunking function:
    - splits by character length into chunks of chunk_size with overlap
    - trims whitespace
    """
    if not text:
        return []
    chunks: List[str] = []
    i = 0
    length = len(text)
    while i < length:
        end = i + chunk_size
        piece = text[i:end]
        chunks.append(piece.strip())
        i = end - overlap
        if i < 0:
            i = 0
    return chunks
