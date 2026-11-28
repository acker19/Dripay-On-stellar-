import logging
import re


class SecretRedactionFilter(logging.Filter):
    _secret_pattern = re.compile(r"S[A-Z2-7]{55}")
    _sensitive_pattern = re.compile(
        r"(?i)\b(password|token|secret|authorization)(\s*[:=]\s*)([^\s,;]+)"
    )

    @classmethod
    def _redact(cls, value):
        if isinstance(value, str):
            value = cls._secret_pattern.sub("[REDACTED]", value)
            return cls._sensitive_pattern.sub(r"\1\2[REDACTED]", value)
        if isinstance(value, tuple):
            return tuple(cls._redact(item) for item in value)
        if isinstance(value, dict):
            return {key: cls._redact(item) for key, item in value.items()}
        return value

    def filter(self, record):
        record.msg = self._redact(record.msg)
        record.args = self._redact(record.args)
        return True
