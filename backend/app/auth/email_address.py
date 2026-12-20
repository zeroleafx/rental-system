"""Validate new account addresses without DNS or mail delivery."""
import re

LOCAL_PART = re.compile(r"[a-z0-9!#$%&'*+/=?^_`{|}~.-]+")
DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def normalize_email(value: str) -> str:
    email = value.strip().casefold()
    name, _, domain = email.partition("@")
    labels = domain.split(".")
    if (len(email) > 254 or len(name) > 64 or not LOCAL_PART.fullmatch(name)
            or name.startswith(".") or name.endswith(".") or ".." in name
            or len(labels) < 2 or not all(DOMAIN_LABEL.fullmatch(label) for label in labels)
            or labels[-1].isdigit()):
        raise ValueError("請輸入有效的 Email")
    return email
