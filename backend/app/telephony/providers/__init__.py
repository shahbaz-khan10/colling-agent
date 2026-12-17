from __future__ import annotations

from app.core.config import Settings
from app.telephony.providers.base import TelephonyProvider


def build_provider(settings: Settings) -> TelephonyProvider | None:
    """The provider named in TELEPHONY_PROVIDER (None = telephony is off)."""
    if settings.telephony_provider == "asterisk":
        from app.telephony.providers.asterisk import AsteriskProvider

        assert settings.asterisk_ari_password is not None
        return AsteriskProvider(
            url=settings.asterisk_ari_url,
            username=settings.asterisk_ari_username,
            password=settings.asterisk_ari_password.get_secret_value(),
            app=settings.asterisk_ari_app,
        )
    if settings.telephony_provider == "twilio":
        from app.telephony.providers.twilio import TwilioProvider

        assert settings.twilio_auth_token is not None
        return TwilioProvider(
            account_sid=settings.twilio_account_sid,
            auth_token=settings.twilio_auth_token.get_secret_value(),
            public_url=settings.telephony_public_url,
            webhook_prefix=f"{settings.api_v1_prefix}/calls",
            max_call_s=int(settings.telephony_max_call_minutes * 60),
        )
    return None


__all__ = ["build_provider"]
