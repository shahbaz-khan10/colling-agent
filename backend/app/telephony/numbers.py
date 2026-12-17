"""Which numbers may be called."""

from __future__ import annotations

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberType

from app.core.config import Settings
from app.core.exceptions import AppError

_CALLABLE = {
    PhoneNumberType.MOBILE,
    PhoneNumberType.FIXED_LINE,
    PhoneNumberType.FIXED_LINE_OR_MOBILE,
    PhoneNumberType.VOIP,
    PhoneNumberType.PERSONAL_NUMBER,
    PhoneNumberType.UAN,
}


class InvalidPhoneNumberError(AppError):
    status_code = 422
    code = "invalid_phone_number"


class NumberNotAllowedError(AppError):
    status_code = 403
    code = "number_not_allowed"


def split_list(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def to_e164(value: str, region: str) -> str | None:
    """The international form (+923001234567), or None if it is not a valid number."""
    try:
        number = phonenumbers.parse(value, region)
    except NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number) or number.extension:
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def normalize(value: str, settings: Settings) -> str:
    """One spelling per caller for storage and the do-not-call list; unknown formats are kept."""
    value = value.strip()
    if value in split_list(settings.telephony_test_extensions):
        return value
    return to_e164(value, settings.telephony_default_region) or value[:40] or "anonymous"


def callable_number(value: str, settings: Settings) -> str:
    """Validate a number for an outbound call and return its international form."""
    value = value.strip()
    if value in split_list(settings.telephony_test_extensions):
        return value
    e164 = to_e164(value, settings.telephony_default_region)
    if e164 is None:
        raise InvalidPhoneNumberError(
            "This is not a valid phone number. Use the international format, for example +923001234567."
        )
    number = phonenumbers.parse(e164)
    allowed = {c.upper() for c in split_list(settings.telephony_allowed_countries)}
    region = phonenumbers.region_code_for_number(number)
    if region not in allowed:
        raise NumberNotAllowedError(
            f"Calls to {region or 'this country'} are not enabled (TELEPHONY_ALLOWED_COUNTRIES)."
        )
    if phonenumbers.number_type(number) not in _CALLABLE:
        raise NumberNotAllowedError("Premium-rate, toll-free and special service numbers are not called.")
    return e164


def dial_target(value: str, settings: Settings) -> str:
    """A configured hand-off target: an extension as it is, a number in international form."""
    if value.isdigit() and len(value) <= 6:
        return value
    return to_e164(value, settings.telephony_default_region) or value
