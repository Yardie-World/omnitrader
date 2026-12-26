from pydantic import BaseModel
from uuid import UUID
from datetime import datetime

class UserResponse(BaseModel):
    id: UUID
    username: str
    email: str
    full_name: str | None
    is_active: bool
    is_superuser: bool
    preferences: dict
    created_at: datetime

class UserUpdate(BaseModel):
    full_name: str | None
    email: str | None
    preferences: dict | None