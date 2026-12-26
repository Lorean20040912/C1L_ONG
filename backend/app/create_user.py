"""Creează primul utilizator pe un server nou (fără date demo):

    docker compose exec api python -m app.create_user --email contabil@firma.md --name "Ion Popescu"

Parola se cere de la tastatură (nu rămâne în istoricul comenzilor). Utilizatorul intră în aplicație, creează
„Baza nouă” (devine administratorul ei) și îi adaugă pe ceilalți din Administrare → Utilizatori, cu roluri.
Rulat din nou pentru un e-mail existent: schimbă parola (de ex. administratorul și-a uitat-o)."""

import argparse
import getpass
import os
import sys

from sqlalchemy import func, select

import app.models  # noqa: F401  (toate modelele, pentru relații)
from app.auth.models import User
from app.core.db import SessionLocal
from app.core.security import hash_password

MIN_LENGTH = 10


def main() -> None:
    p = argparse.ArgumentParser(description="Creează / resetează un utilizator ContaHub")
    p.add_argument("--email", required=True)
    p.add_argument("--name", help="numele complet (obligatoriu pentru un utilizator nou)")
    a = p.parse_args()
    email = a.email.strip().lower()
    if "@" not in email:
        sys.exit("E-mail invalid")
    password = os.environ.get("CONTAHUB_NEW_PASSWORD") or getpass.getpass("Parola: ")
    if not os.environ.get("CONTAHUB_NEW_PASSWORD") and getpass.getpass("Parola din nou: ") != password:
        sys.exit("Parolele nu coincid")
    if len(password) < MIN_LENGTH:
        sys.exit(f"Parola are cel puțin {MIN_LENGTH} caractere")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if user is None:
            if not a.name:
                sys.exit("Pentru un utilizator nou indicați --name")
            db.add(User(email=email, full_name=a.name.strip(), password_hash=hash_password(password), must_change_password=False))
            what = "creat"
        else:
            user.password_hash, user.is_active = hash_password(password), True
            user.password_failures, user.password_locked_until = 0, None
            what = "parola schimbată"
        db.commit()
    print(f"{email}: {what}")


if __name__ == "__main__":
    main()
