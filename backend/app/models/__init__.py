"""ORM models.

Every model must be imported here so Alembic autogenerate can see it.
Planned for later phases: Product, Customer, Campaign, Call, Order, AIAgent.
Each will reference `organizations.id`.
"""

from app.models.conversation import (
    Conversation,
    ConversationChannel,
    ConversationMessage,
    MessageRole,
    ResponseMode,
)
from app.models.organization import Organization
from app.models.user import User, UserRole

__all__ = [
    "Conversation",
    "ConversationChannel",
    "ConversationMessage",
    "MessageRole",
    "Organization",
    "ResponseMode",
    "User",
    "UserRole",
]
