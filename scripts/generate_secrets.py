#!/usr/bin/env python3
"""Print fresh secrets for .env. Uses only the Python standard library."""

import base64
import os
import secrets

print("# Paste into your .env (keep a copy of the encryption key somewhere safe and offline)")
print(f"GOLDSEEKER_ENCRYPTION_KEYS={base64.urlsafe_b64encode(os.urandom(32)).decode()}")
pw = secrets.token_urlsafe(24)
print(f"POSTGRES_PASSWORD={pw}")
print(f"GOLDSEEKER_DATABASE_URL=postgresql+psycopg://goldseeker:{pw}@db:5432/goldseeker")
