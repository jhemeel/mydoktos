"""One standard form for phone numbers: E.164, for example +2348012345678."""
import phonenumbers


class InvalidPhone(Exception):
    pass


def normalize_phone(raw: str) -> str:
    """Nigerian numbers may be typed as 0801..., 234801... or +234801...
    All become +234801... Anything invalid raises InvalidPhone."""
    raw = (raw or "").strip()
    try:
        parsed = phonenumbers.parse(raw, "NG")
    except phonenumbers.NumberParseException as exc:
        raise InvalidPhone("Enter a valid phone number") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise InvalidPhone("Enter a valid phone number")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)