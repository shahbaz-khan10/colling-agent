"""AI brain (Phase 2): provider-based LLM access, conversation memory,
persona prompts and output guardrails.

    providers/   LLMProvider interface + Ollama implementation
    services/    LLMService (metrics), ConversationStore (PostgreSQL),
                 ConversationService (the turn loop)
    prompts/     persona and response-mode system prompts
    safety/      output shaping and unverified-claim checks
    knowledge.py retriever interface for verified facts (RAG in Phase 6)
    runtime.py   wiring: builds the services for the app lifespan
"""
