import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class LocalFernetVault:
    def __init__(self):
        configured_key = settings.KEYVAULT_FERNET_KEY
        if configured_key:
            key = configured_key.encode()
        elif settings.DEBUG:
            digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
            key = base64.urlsafe_b64encode(digest)
        else:
            raise ImproperlyConfigured("KEYVAULT_FERNET_KEY must be configured outside debug mode.")
        try:
            self._fernet = Fernet(key)
        except (TypeError, ValueError) as exc:
            raise ImproperlyConfigured("KEYVAULT_FERNET_KEY must be a valid Fernet key.") from exc

    def encrypt(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode()).decode()
        except (InvalidToken, ValueError) as exc:
            raise ValueError("Wallet secret could not be decrypted.") from exc
