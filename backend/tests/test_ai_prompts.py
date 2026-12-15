from __future__ import annotations

from app.ai.knowledge import KnowledgeSnippet
from app.ai.prompts import Persona, ResponseLimits, build_system_prompt

LIMITS = ResponseLimits(max_sentences=3, max_chars=350)


def test_default_prompt_states_identity_rules_and_no_knowledge() -> None:
    prompt = build_system_prompt(persona=Persona(), mode="phone", limits=LIMITS, knowledge=[])
    assert "professional AI sales assistant" in prompt
    assert "You are an AI, not a human" in prompt
    assert "Never invent or estimate prices" in prompt
    assert "Never offer or promise a discount" in prompt
    assert "You cannot take actions" in prompt
    assert "None is available yet" in prompt
    assert "PHONE CALL MODE" in prompt
    assert "1 to 3 short sentences, under 350 characters" in prompt
    assert "American English" in prompt


def test_persona_and_british_variant() -> None:
    prompt = build_system_prompt(
        persona=Persona(assistant_name="Ava", company_name="Acme", english_variant="british"),
        mode="chat",
        limits=LIMITS,
        knowledge=[],
    )
    assert prompt.startswith("You are Ava, a professional AI sales assistant for Acme.")
    assert "British English" in prompt
    assert "TEXT CHAT MODE" in prompt and "PHONE CALL MODE" not in prompt


def test_verified_knowledge_is_injected() -> None:
    prompt = build_system_prompt(
        persona=Persona(),
        mode="phone",
        limits=LIMITS,
        knowledge=[KnowledgeSnippet(text="Basic plan: $10 per month.", source="product:1")],
    )
    assert "VERIFIED INFORMATION (the only facts you may state):\n- Basic plan: $10 per month." in prompt
    assert "None is available yet" not in prompt
