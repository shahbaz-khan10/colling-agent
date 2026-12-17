"""Sales intelligence (Phase 7).

- `playbook.py`: the configurable part: stages, objection guidance, score weights
- `signals.py`: what one message says (budget, objection, interest, ...), by rules
- `state.py`: what the whole conversation says so far, and the next sensible step
- `scoring.py`: the lead score with its reasons and evidence
- `advisor.py`: products that fit the customer, from the Phase 6 catalogue
- `service.py`: joins these to the conversation and keeps the lead up to date
- `insights.py`: a deeper reading by the language model, after the conversation
- `store.py`: leads, assessments, outcomes and analytics in PostgreSQL

Everything needed *during* a conversation is rule-based: it adds milliseconds, not
a second model call, and every conclusion can be traced to the customer's words.
"""
