import os
from typing import Optional, List, Dict
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator, PostgresDsn
from functools import lru_cache
import logging


class Settings(BaseSettings):
    APP_NAME: str = "RAG FAQ Chatbot"
    APP_VERSION: str = "1.0.0"
    APP_DESCRIPTION: str = "Chatbot intelligent base sur RAG pour la gestion des FAQ d'entreprise"
    DEBUG: bool = False
    ENVIRONMENT: str = Field(default="development", json_schema_extra={'env': 'ENV'})
    
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    RELOAD: bool = False
    WORKERS: int = 1
    
    SECRET_KEY: str = Field(..., min_length=32, json_schema_extra={'env': 'SECRET_KEY'})
    JWT_SECRET_KEY: str = Field(..., min_length=32, json_schema_extra={'env': 'JWT_SECRET_KEY'})
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    GITHUB_TOKEN: Optional[str] = Field(None, min_length=32, json_schema_extra={'env': 'GITHUB_TOKEN'})
    PASSWORD_MIN_LENGTH: int = 12
    BCRYPT_ROUNDS: int = 12
    
    DATABASE_URL: PostgresDsn = Field(..., json_schema_extra={'env': 'DATABASE_URL'}) 
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_ECHO: bool = False
    
    TEST_DATABASE_URL: Optional[str] = None
    
    @field_validator("DATABASE_URL", mode='before')
    @classmethod
    def validate_database_url(cls, v):
        if not v.startswith(("postgresql://", "sqlite:///")):
            raise ValueError("DATABASE_URL doit commencer par postgresql:// ou sqlite:///")
        return v
    
    REDIS_URL: str = Field(default="redis://localhost:6379/0", json_schema_extra={'env': 'REDIS_URL'})
    REDIS_CACHE_TTL: int = 3600
    REDIS_SESSION_TTL: int = 86400
    
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    EMBEDDING_DIMENSION: int = 384
    EMBEDDING_BATCH_SIZE: int = 32

    MAX_CONCURRENT_UPLOADS: int = 5

    HUGGINGFACE_API_KEY: Optional[str] = Field(None, json_schema_extra={'env': 'HUGGINGFACE_API_KEY'})
    
    CHROMADB_HOST: str = "localhost"
    CHROMADB_PORT: int = 8001
    CHROMADB_COLLECTION_NAME: str = "faq_documents"
    CHROMADB_PERSIST_DIRECTORY: str = "./data/chromadb"
    CHROMADB_DISTANCE_METRIC: str = "cosine"
    
    PINECONE_API_KEY: Optional[str] = Field(None, json_schema_extra={'env': 'PINECONE_API_KEY'})
    PINECONE_ENVIRONMENT: Optional[str] = Field(None, json_schema_extra={'env': 'PINECONE_ENVIRONMENT'})
    PINECONE_INDEX_NAME: str = "faq-chatbot"
    
    WEAVIATE_URL: Optional[str] = Field(None, json_schema_extra={'env': 'WEAVIATE_URL'})
    WEAVIATE_API_KEY: Optional[str] = Field(None, json_schema_extra={'env': 'WEAVIATE_API_KEY'})
    
    RAG_CHUNK_SIZE: int = 512
    RAG_CHUNK_OVERLAP: int = 50
    RAG_TOP_K_DOCUMENTS: int = 5
    RAG_SIMILARITY_THRESHOLD: float = 0.1
    RAG_MAX_CONTEXT_LENGTH: int = 4000
    
    RAG_SYSTEM_PROMPT: str = """Vous êtes un assistant IA specialise dans les FAQ d'entreprise. 
    Utilisez uniquement les informations fournies dans le contexte pour repondre aux questions. 
    Si vous ne trouvez pas d'information pertinente, dites-le clairement."""
    
    RAG_HUMAN_PROMPT_TEMPLATE: str = """Contexte: {context}
    
    Question: {question}
    
    Reponse:"""
    
    # File upload settings
    UPLOAD_MAX_SIZE: int = 10 * 1024 * 1024
    MAX_FILE_SIZE: int = UPLOAD_MAX_SIZE  # Alias for compatibility
    UPLOAD_ALLOWED_EXTENSIONS: List[str] = [".pdf", ".txt", ".docx", ".md"]
    UPLOAD_DIRECTORY: str = "./uploads/data"
    UPLOAD_DIR: str = UPLOAD_DIRECTORY  # Alias for compatibility
    DOCUMENTS_DIRECTORY: str = "./data/documents"
    
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    LOG_FILE: Optional[str] = None
    LOG_MAX_SIZE: int = 10 * 1024 * 1024
    LOG_BACKUP_COUNT: int = 5
        
    @field_validator("LOG_LEVEL", mode='before')
    @classmethod
    def validate_log_level(cls, v):
        valid_levels = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        if v.upper() not in valid_levels:
            raise ValueError(f"LOG_LEVEL doit être un de: {valid_levels}")
        return v.upper()
    
    # CORS settings - CRITICAL for frontend integration
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",     # React dev server
        "http://localhost:5173",     # Vite dev server  
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
        "http://localhost:3001",     # Alternative React port
        "http://127.0.0.1:3001",
    ]
    CORS_ALLOW_CREDENTIALS: bool = True
    CORS_ALLOW_METHODS: List[str] = ["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"]
    CORS_ALLOW_HEADERS: List[str] = [
        "Accept",
        "Accept-Language", 
        "Content-Language",
        "Content-Type",
        "Authorization",
        "X-Requested-With",
        "X-Request-ID",
        "X-Client-Version"
    ]
    
    # Rate limiting
    RATE_LIMIT_REQUESTS: int = 100
    RATE_LIMIT_PERIOD: int = 60
    RATE_LIMIT_BURST: int = 20
    
    # WebSocket settings
    WEBSOCKET_PING_INTERVAL: int = 20
    WEBSOCKET_PING_TIMEOUT: int = 10
    WEBSOCKET_MAX_CONNECTIONS: int = 1000
    
    # Monitoring and metrics
    ENABLE_METRICS: bool = True
    METRICS_PORT: int = 9090
    HEALTH_CHECK_ENDPOINT: str = "/health"
    
    # Caching settings
    CACHE_TTL_EMBEDDINGS: int = 86400
    CACHE_TTL_RESPONSES: int = 3600
    CACHE_TTL_DOCUMENTS: int = 7200
    
    # User and conversation limits
    MAX_CONVERSATION_HISTORY: int = 50
    MAX_DAILY_REQUESTS_PER_USER: int = 1000
    DEFAULT_RESPONSE_LANGUAGE: str = "fr"
    SUPPORTED_LANGUAGES: List[str] = ["fr", "en"]
    
    # OpenAI (optionnel — fallback)
    OPENAI_API_KEY: Optional[str] = Field(None, json_schema_extra={'env': 'OPENAI_API_KEY'})
    OPENAI_BASE_URL: Optional[str] = Field(None, json_schema_extra={'env': 'OPENAI_BASE_URL'})
    OPENAI_MODEL: str = "gpt-5"
    OPENAI_MAX_TOKENS: int = 1000
    OPENAI_TEMPERATURE: float = 0.7
    OPENAI_TOP_P: float = 1.0
    OPENAI_FREQUENCY_PENALTY: float = 0.0
    OPENAI_PRESENCE_PENALTY: float = 0.0

    # Arcee (nouveau / alternatif au-dessus)
    ARCEE_API_KEY: Optional[str] = Field(None, json_schema_extra={'env': 'ARCEE_API_KEY'})
    ARCEE_API_URL: Optional[str] = Field(None, json_schema_extra={'env': 'ARCEE_API_URL'})
    ARCEE_MODEL: str = Field("auto", json_schema_extra={'env': 'ARCEE_MODEL'})

    # Optional: OpenAI Embeddings (if you want to replace SentenceTransformer)
    USE_OPENAI_EMBEDDINGS: bool = False
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"

    def get_openai_config(self) -> dict:
        return {
            "api_key": self.OPENAI_API_KEY,
            "base_url": self.OPENAI_BASE_URL,
            "model": self.OPENAI_MODEL,
            "max_tokens": self.OPENAI_MAX_TOKENS,
            "temperature": self.OPENAI_TEMPERATURE,
            "top_p": self.OPENAI_TOP_P,
            "frequency_penalty": self.OPENAI_FREQUENCY_PENALTY,
            "presence_penalty": self.OPENAI_PRESENCE_PENALTY,
        }

    def get_arcee_config(self) -> dict:
        return {
            "api_key": self.ARCEE_API_KEY,
            "api_url": self.ARCEE_API_URL,
            "model": self.ARCEE_MODEL,
        }

    def get_llm_config(self) -> Dict[str, Optional[str]]:
        """
        Return the active LLM provider config.
        Priority: ARCEE if present, else OPENAI if present.
        """
        if self.ARCEE_API_KEY:
            return {"provider": "arcee", **self.get_arcee_config()}
        if self.OPENAI_API_KEY:
            return {"provider": "openai", **self.get_openai_config()}
        return {"provider": None}

    def is_llm_configured(self) -> bool:
        cfg = self.get_llm_config()
        return bool(cfg.get("provider"))

    # Admin settings
    ADMIN_EMAIL: Optional[str] = Field(None, json_schema_extra={'env': 'ADMIN_EMAIL'})
    ADMIN_PASSWORD: Optional[str] = Field(None, json_schema_extra={'env': 'ADMIN_PASSWORD'})
    
    # Email settings
    SMTP_HOST: Optional[str] = Field(None, json_schema_extra={'env': 'SMTP_HOST'})
    SMTP_PORT: int = 587
    SMTP_USERNAME: Optional[str] = Field(None, json_schema_extra={'env': 'SMTP_USERNAME'})
    SMTP_PASSWORD: Optional[str] = Field(None, json_schema_extra={'env': 'SMTP_PASSWORD'})
    SMTP_USE_TLS: bool = True
    
    # Analytics
    GOOGLE_ANALYTICS_ID: Optional[str] = Field(None, json_schema_extra={'env': 'GOOGLE_ANALYTICS_ID'})
    
    # Frontend-specific settings
    FRONTEND_URL: str = Field(default="http://localhost:3000", json_schema_extra={'env': 'FRONTEND_URL'})
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True
    )
        
    @field_validator("CORS_ORIGINS", mode='before')
    @classmethod
    def parse_cors_origins(cls, v):
        if isinstance(v, str):
            # Handle comma-separated string or single URL
            origins = [origin.strip() for origin in v.split(",") if origin.strip()]
            
            # Add common development origins if not in production
            development_origins = [
                "http://localhost:3000",
                "http://localhost:5173", 
                "http://127.0.0.1:3000",
                "http://127.0.0.1:5173"
            ]
            
            # Combine and deduplicate
            all_origins = list(set(origins + development_origins))
            return all_origins
        return v if isinstance(v, list) else ["*"]
    
    @property
    def database_url_async(self) -> str:
        return str(self.DATABASE_URL).replace("postgresql://", "postgresql+asyncpg://")
    
    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT.lower() in ["development", "dev", "local"]
    
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() in ["production", "prod"]
    
    @property
    def log_level_int(self) -> int:
        return getattr(logging, self.LOG_LEVEL)
    
    def get_chromadb_config(self) -> dict:
        return {
            "host": self.CHROMADB_HOST,
            "port": self.CHROMADB_PORT,
            "collection_name": self.CHROMADB_COLLECTION_NAME,
            "persist_directory": self.CHROMADB_PERSIST_DIRECTORY,
            "distance_metric": self.CHROMADB_DISTANCE_METRIC,
        }
    
    def get_rag_config(self) -> dict:
        return {
            "chunk_size": self.RAG_CHUNK_SIZE,
            "chunk_overlap": self.RAG_CHUNK_OVERLAP,
            "top_k": self.RAG_TOP_K_DOCUMENTS,
            "similarity_threshold": self.RAG_SIMILARITY_THRESHOLD,
            "max_context_length": self.RAG_MAX_CONTEXT_LENGTH,
            "system_prompt": self.RAG_SYSTEM_PROMPT,
            "human_prompt_template": self.RAG_HUMAN_PROMPT_TEMPLATE,
        }
    
    def get_cors_config(self) -> dict:
        """Get CORS configuration for frontend integration"""
        return {
            "allow_origins": self.CORS_ORIGINS,
            "allow_credentials": self.CORS_ALLOW_CREDENTIALS,
            "allow_methods": self.CORS_ALLOW_METHODS,
            "allow_headers": self.CORS_ALLOW_HEADERS,
        }


@lru_cache()
def get_settings() -> Settings:
    return Settings()


def validate_environment():
    """Validate required environment variables"""
    settings = get_settings()
    
    required_vars = [
        "SECRET_KEY",
        "JWT_SECRET_KEY", 
        "DATABASE_URL",
        # Keep GITHUB_TOKEN required if your app depends on Github integration
        "GITHUB_TOKEN",
    ]
    
    missing_vars = []
    for var in required_vars:
        if not getattr(settings, var, None):
            missing_vars.append(var)
    
    # require at least one LLM provider key (ARCEE or OPENAI)
    if not settings.is_llm_configured():
        missing_vars.append("OPENAI_API_KEY or ARCEE_API_KEY")
    
    if missing_vars:
        raise ValueError(f"Variables d'environnement manquantes: {', '.join(missing_vars)}")
    
    return True


def setup_directories():
    """Create necessary directories if they don't exist"""
    settings = get_settings()
    
    directories = [
        settings.UPLOAD_DIRECTORY,
        settings.DOCUMENTS_DIRECTORY,
        settings.CHROMADB_PERSIST_DIRECTORY,
        os.path.dirname(settings.CHROMADB_PERSIST_DIRECTORY),
        "./logs"  # For log files
    ]
    
    for directory in directories:
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)
            print(f"Created directory: {directory}")


def get_database_url(async_driver: bool = False) -> str:
    """Get database URL with optional async driver"""
    settings = get_settings()
    if async_driver:
        return settings.database_url_async
    return str(settings.DATABASE_URL)


def is_feature_enabled(feature: str) -> bool:
    """Check if a specific feature is enabled"""
    settings = get_settings()
    feature_map = {
        "metrics": settings.ENABLE_METRICS,
        "debug": settings.DEBUG,
        "email": bool(settings.SMTP_HOST),
        "analytics": bool(settings.GOOGLE_ANALYTICS_ID),
        "development": settings.is_development,
        "production": settings.is_production,
    }
    return feature_map.get(feature, False)


def get_frontend_config() -> dict:
    """Get configuration data that can be safely shared with frontend"""
    settings = get_settings()
    
    return {
        "app_name": settings.APP_NAME,
        "app_version": settings.APP_VERSION,
        "api_url": f"http://{settings.HOST}:{settings.PORT}/api/v1",
        "websocket_url": f"ws://{settings.HOST}:{settings.PORT}/ws",
        "environment": settings.ENVIRONMENT,
        "supported_languages": settings.SUPPORTED_LANGUAGES,
        "default_language": settings.DEFAULT_RESPONSE_LANGUAGE,
        "max_file_size": settings.MAX_FILE_SIZE,
        "allowed_extensions": settings.UPLOAD_ALLOWED_EXTENSIONS,
        "features": {
            "file_upload": True,
            "real_time_chat": True,
            "conversation_history": True,
            "document_management": True,
        }
    }


settings = get_settings()

__all__ = [
    "Settings",
    "get_settings", 
    "validate_environment",
    "setup_directories",
    "get_database_url",
    "is_feature_enabled",
    "get_frontend_config",
    "settings"
]
