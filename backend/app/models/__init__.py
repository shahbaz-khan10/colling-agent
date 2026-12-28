"""ORM models.

Every model must be imported here so Alembic autogenerate can see it.
Planned for later phases: Campaign, Order, AIAgent.
Each will reference `organizations.id`.
"""

from app.models.appointment import Appointment
from app.models.campaign import Campaign, CampaignLead
from app.models.call import Call, CallDirection, CallStatus, DoNotCall, HandoffStatus
from app.models.conversation import (
    Conversation,
    ConversationChannel,
    ConversationMessage,
    MessageRole,
    ResponseMode,
)
from app.models.conversation_event import ConversationEvent
from app.models.crm import (
    Activity,
    ActivityKind,
    Customer,
    FollowUp,
    FollowUpKind,
    FollowUpStatus,
    PipelineStatus,
)
from app.models.intelligence import ProductResearchReport, Prospect
from app.models.organization import Organization
from app.models.product import (
    ChunkKind,
    DocumentType,
    KnowledgeChunk,
    KnowledgeDocument,
    Product,
    StockStatus,
)
from app.models.sales import Lead, LeadAssessment, LeadStatus, OutcomeType, SalesOutcome
from app.models.user import User, UserRole, UserSession

__all__ = [
    "Appointment",
    "Campaign",
    "CampaignLead",
    "Call",
    "CallDirection",
    "CallStatus",
    "DoNotCall",
    "HandoffStatus",
    "Conversation",
    "ChunkKind",
    "ConversationChannel",
    "ConversationEvent",
    "ConversationMessage",
    "DocumentType",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "Lead",
    "LeadAssessment",
    "LeadStatus",
    "MessageRole",
    "Organization",
    "OutcomeType",
    "Product",
    "ProductResearchReport",
    "Prospect",
    "ResponseMode",
    "SalesOutcome",
    "StockStatus",
    "User",
    "UserRole",
    "UserSession",
    "Activity",
    "ActivityKind",
    "Customer",
    "FollowUp",
    "FollowUpKind",
    "FollowUpStatus",
    "PipelineStatus",
]
