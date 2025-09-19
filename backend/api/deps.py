from typing import Generator, Optional, Dict, Any
from datetime import datetime
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
import logging

from core.config import settings
from core.database import get_db
from core.security import token_manager, SecurityException
from models.user import User, UserRole

logger = logging.getLogger(__name__)

security = HTTPBearer()


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db)
) -> User:
    
    if not credentials or not credentials.credentials:
        logger.warning("No credentials provided")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No credentials provided",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    try:
        # Verify token using our custom token manager
        payload = token_manager.verify_token(credentials.credentials, "access")
        user_id = payload.get("sub")
        
        if user_id is None:
            logger.warning("No user ID in token payload")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload",
                headers={"WWW-Authenticate": "Bearer"},
            )
            
    except SecurityException as e:
        logger.warning(f"Token verification failed: {e.detail}")
        raise HTTPException(
            status_code=e.status_code,
            detail=e.detail,
            headers={"WWW-Authenticate": "Bearer"},
        )
    except Exception as e:
        logger.error(f"Unexpected error during token verification: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Get user from database
    try:
        user = db.query(User).filter(User.id == int(user_id)).first()
        if user is None:
            logger.warning(f"User not found with ID: {user_id}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
                headers={"WWW-Authenticate": "Bearer"},
            )
            
        if not user.is_active:
            logger.warning(f"Inactive user attempted access: {user_id}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Inactive user"
            )
        
        return user
        
    except Exception as e:
        if isinstance(e, HTTPException):
            raise
        logger.error(f"Database error while fetching user: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database error"
        )


def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    return current_user


def get_current_admin_user(
    current_user: User = Depends(get_current_active_user)
) -> User:
    
    if current_user.role != UserRole.ADMIN:
        logger.warning(f"Non-admin user {current_user.id} attempted admin access")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions"
        )
    return current_user


def get_current_moderator_user(
    current_user: User = Depends(get_current_active_user)
) -> User:
    
    if current_user.role not in [UserRole.ADMIN, UserRole.MODERATOR]:
        logger.warning(f"User {current_user.id} with role {current_user.role} attempted moderator access")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions"
        )
    return current_user


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(HTTPBearer(auto_error=False)),
    db: Session = Depends(get_db)
) -> Optional[User]:
    
    if credentials is None or not credentials.credentials:
        return None
    
    try:
        payload = token_manager.verify_token(credentials.credentials, "access")
        user_id = payload.get("sub")
        if user_id is None:
            return None
            
        user = db.query(User).filter(User.id == int(user_id)).first()
        return user if user and user.is_active else None
        
    except (SecurityException, Exception) as e:
        logger.debug(f"Optional user authentication failed: {e}")
        return None


def validate_permissions(required_role: UserRole):
    
    def permission_checker(
        current_user: User = Depends(get_current_active_user)
    ) -> User:
        role_hierarchy = {
            UserRole.USER: 1,
            UserRole.MODERATOR: 2,
            UserRole.ADMIN: 3
        }
        
        user_level = role_hierarchy.get(current_user.role, 0)
        required_level = role_hierarchy.get(required_role, 999)
        
        if user_level < required_level:
            logger.warning(f"User {current_user.id} lacks required role {required_role}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied. Required role: {required_role.value}"
            )
        return current_user
    
    return permission_checker


class RateLimiter:
    
    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.requests = {}
    
    def __call__(self, request: Request):
        """Check if request is within rate limits"""
        
        client_ip = request.client.host if request.client else "unknown"
        user_agent = request.headers.get("user-agent", "")
        client_id = f"{client_ip}:{hash(user_agent)}"
        
        current_time = datetime.utcnow()
        
        if client_id not in self.requests:
            self.requests[client_id] = []
        
        client_requests = self.requests[client_id]
        
        # Clean old requests
        cutoff_time = current_time.timestamp() - self.window_seconds
        client_requests[:] = [req_time for req_time in client_requests if req_time > cutoff_time]
        
        if len(client_requests) >= self.max_requests:
            logger.warning(f"Rate limit exceeded for client {client_id}")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded. Max {self.max_requests} requests per {self.window_seconds} seconds"
            )
        
        client_requests.append(current_time.timestamp())


class AuthenticatedRateLimiter:
    
    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.user_requests = {}
    
    def __call__(self, current_user: User = Depends(get_current_active_user)):
        
        user_id = current_user.id
        current_time = datetime.utcnow()
        
        if user_id not in self.user_requests:
            self.user_requests[user_id] = []
        
        user_request_times = self.user_requests[user_id]
        
        # Clean old requests
        cutoff_time = current_time.timestamp() - self.window_seconds
        user_request_times[:] = [req_time for req_time in user_request_times if req_time > cutoff_time]
        
        # Role-based rate limit multipliers
        max_requests = self.max_requests
        if current_user.role == UserRole.ADMIN:
            max_requests *= 5
        elif current_user.role == UserRole.MODERATOR:
            max_requests *= 2
        
        if len(user_request_times) >= max_requests:
            logger.warning(f"Rate limit exceeded for user {user_id}")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for user. Max {max_requests} requests per {self.window_seconds} seconds"
            )
        
        user_request_times.append(current_time.timestamp())


def get_rate_limiter(max_requests: int = 100, window_seconds: int = 60):
    return RateLimiter(max_requests, window_seconds)


def get_authenticated_rate_limiter(max_requests: int = 50, window_seconds: int = 60):
    return AuthenticatedRateLimiter(max_requests, window_seconds)


def get_user_context(
    request: Request,
    current_user: Optional[User] = Depends(get_optional_user)
) -> Dict[str, Any]:
    
    return {
        "user": current_user,
        "user_id": current_user.id if current_user else None,
        "is_authenticated": current_user is not None,
        "client_ip": request.client.host if request.client else "unknown",
        "user_agent": request.headers.get("user-agent"),
        "timestamp": datetime.utcnow(),
        "permissions": {
            "is_admin": current_user.role == UserRole.ADMIN if current_user else False,
            "is_moderator": current_user.role in [UserRole.ADMIN, UserRole.MODERATOR] if current_user else False,
            "can_upload": current_user is not None,
            "can_chat": current_user is not None,
        }
    }


def require_admin_or_owner(resource_owner_id_field: str = "user_id"):
    
    def check_admin_or_owner(
        current_user: User = Depends(get_current_active_user),
        **kwargs
    ) -> User:
        # If user is admin, allow access
        if current_user.role == UserRole.ADMIN:
            return current_user
        
        # Check if user owns the resource
        resource_owner_id = kwargs.get(resource_owner_id_field)
        if resource_owner_id and current_user.id == resource_owner_id:
            return current_user
        
        logger.warning(f"User {current_user.id} attempted unauthorized access to resource")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only access your own resources or need admin privileges"
        )
    
    return check_admin_or_owner


def require_role_or_higher(minimum_role: UserRole):
    
    def check_role(current_user: User = Depends(get_current_active_user)) -> User:
        role_hierarchy = {
            UserRole.USER: 1,
            UserRole.MODERATOR: 2,
            UserRole.ADMIN: 3
        }
        
        user_level = role_hierarchy.get(current_user.role, 0)
        required_level = role_hierarchy.get(minimum_role, 999)
        
        if user_level < required_level:
            logger.warning(f"User {current_user.id} lacks minimum role {minimum_role}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Minimum required role: {minimum_role.value}"
            )
        
        return current_user
    
    return check_role


class RequestLogger:
    
    def __init__(self, log_requests: bool = True):
        self.log_requests = log_requests
        self.request_log = []
    
    def __call__(
        self, 
        request: Request,
        current_user: Optional[User] = Depends(get_optional_user)
    ):
        if self.log_requests:
            log_entry = {
                "timestamp": datetime.utcnow(),
                "method": request.method,
                "url": str(request.url),
                "client_ip": request.client.host if request.client else "unknown",
                "user_id": current_user.id if current_user else None,
                "user_role": current_user.role if current_user else None,
            }
            self.request_log.append(log_entry)
            
            # Keep only last 1000 entries
            if len(self.request_log) > 1000:
                self.request_log = self.request_log[-1000:]
    
    def get_recent_logs(self, limit: int = 100) -> list:
        return self.request_log[-limit:]



def create_rate_limiter(max_requests: int = 100, window_seconds: int = 60):
    return Depends(get_rate_limiter(max_requests, window_seconds))

def create_authenticated_rate_limiter(max_requests: int = 50, window_seconds: int = 60):
    return Depends(get_authenticated_rate_limiter(max_requests, window_seconds))

def create_request_logger(log_requests: bool = True):
    return Depends(RequestLogger(log_requests))

# Simple dependency functions without pre-configuration
def get_admin_user():
    return Depends(get_current_admin_user)

def get_moderator_user():
    return Depends(get_current_moderator_user)

def get_active_user():
    return Depends(get_current_active_user)

def get_admin_permission():
    return Depends(validate_permissions(UserRole.ADMIN))

def get_moderator_permission():
    return Depends(validate_permissions(UserRole.MODERATOR))


__all__ = [
    "get_current_user",
    "get_current_active_user", 
    "get_current_admin_user",
    "get_current_moderator_user",
    "get_optional_user",
    "get_user_context",
    "validate_permissions",
    "require_admin_or_owner",
    "require_role_or_higher",
    "RateLimiter",
    "AuthenticatedRateLimiter",
    "get_rate_limiter",
    "get_authenticated_rate_limiter",
    "RequestLogger",
    "create_rate_limiter",
    "create_authenticated_rate_limiter", 
    "create_request_logger",
    "get_admin_user",
    "get_moderator_user",
    "get_active_user",
    "get_admin_permission",
    "get_moderator_permission",
]