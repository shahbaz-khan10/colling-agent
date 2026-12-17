"""Phone calls (Phase 8).

- `providers/`: one adapter per telephone system (Asterisk, Twilio)
- `media.py`: the live audio of one call, independent of the provider
- `session.py`: connects that audio to the Phase 5 conversation engine
- `service.py`: the life of a call: permission, dialling, hand-off, history
"""
