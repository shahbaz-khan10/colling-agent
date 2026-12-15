"""ORM models.

Every model must be imported here so Alembic autogenerate can see it.
Planned for later phases: Customer, Campaign, Call, Order, AIAgent.
Each will reference `organizations.id`.
"""

from app.models.conversation import (
    Conversation,
    ConversationChannel,
    ConversationMessage,
    MessageRole,
    ResponseMode,
)
from app.models.conversation_event import ConversationEvent
from app.models.organization import Organization
from app.models.product import (
    ChunkKind,
    DocumentType,
    KnowledgeChunk,
    KnowledgeDocument,
    Product,
    StockStatus,
)
from app.models.user import User, UserRole

__all__ = [
    "Conversation",
    "ChunkKind",
    "ConversationChannel",
    "ConversationEvent",
    "ConversationMessage",
    "DocumentType",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "MessageRole",
    "Organization",
    "Product",
    "ResponseMode",
    "StockStatus",
    "User",
    "UserRole",
]
