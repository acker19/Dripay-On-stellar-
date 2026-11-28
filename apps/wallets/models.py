import uuid

from django.db import models


class Wallet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_type = models.CharField(max_length=24)
    public_key = models.CharField(max_length=56, unique=True)
    secret_ciphertext = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=24, default="PENDING")
    last_error = models.TextField(blank=True)
    funded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def set_secret(self, secret):
        from apps.wallets.key_vault import LocalFernetVault

        self.secret_ciphertext = LocalFernetVault().encrypt(secret)

    def get_secret(self):
        if not self.secret_ciphertext:
            raise ValueError("This wallet has no locally stored secret.")
        from apps.wallets.key_vault import LocalFernetVault

        return LocalFernetVault().decrypt(self.secret_ciphertext)
