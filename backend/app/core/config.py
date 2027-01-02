"""Configurația aplicației, citită din variabilele de mediu (.env)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    database_url: str = "postgresql+psycopg://contahub:contahub@localhost:5432/contahub"
    # rolul aplicației (fără superuser/BYPASSRLS), ca politicile RLS să se aplice; migrările și seed-ul
    # folosesc `database_url` (proprietarul schemei). Gol = aplicația folosește `database_url`.
    app_database_url: str | None = None
    # crearea rolului de aplicație la migrare (parola vine din mediu)
    app_db_user: str | None = None
    app_db_password: str | None = None
    # în producție: pornirea e refuzată dacă rolul bazei de date ocolește RLS
    require_rls_role: bool = False
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "schimba-acest-secret-in-env"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 7

    cors_origins: str = "http://localhost:5173"

    # cheia Fernet pentru IDNP (app/core/crypto.py); goală = derivată din jwt_secret
    personal_data_key: str | None = None
    # cheia de criptare a datelor sensibile (IBAN-urile conturilor bancare); orice șir lung și aleator
    encryption_key: str = "schimba-cheia-de-criptare-in-env"

    # asistentul AI (Claude API); fără cheie, chatul răspunde cu un mesaj clar că nu e configurat
    anthropic_api_key: str | None = None
    ai_model: str = "claude-sonnet-5-5"
    # furnizorul care citește facturile scanate: anthropic | azure_openai | azure_docint (app/ai/providers.py)
    ai_provider: str = "anthropic"
    # Google Gemini (AI Studio): asistentul și citirea facturilor; ASSISTANT_PROVIDER = anthropic | gemini (gol = automat)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    # al doilea model, mai precis, doar pentru facturile la care primul nu iese la socoteală (gol = fără)
    gemini_strong_model: str | None = "gemini-3.8-flash"
    assistant_provider: str | None = None
    # Azure OpenAI (model cu vision, ex. gpt-4o): numele implementării (deployment) din portalul Azure
    azure_openai_endpoint: str | None = None
    azure_openai_api_key: str | None = None
    azure_openai_deployment: str | None = None
    azure_openai_api_version: str = "2024-10-21"
    # Azure AI Document Intelligence (prebuilt-invoice)
    azure_docint_endpoint: str | None = None
    azure_docint_key: str | None = None

    # sincronizarea surselor de documente (nicio cheie reală în depozit: totul din mediu)
    # rădăcina permisă pentru sursele „folder pe server”; goală = folderele de pe server nu se sincronizează
    document_sync_root: str | None = None
    # cheia API Google (opțională) pentru foldere Drive partajate prin link public; goală = Drive nu se sincronizează
    google_api_key: str | None = None
    # la câte minute worker-ul verifică sursele scadente (0 = sincronizare automată oprită)
    document_sync_tick_minutes: int = 15

    # stocarea externă a originalelor (app/storage): niciun secret în depozit, totul din mediu
    # rădăcina folderului local (furnizorul „folder local”); goală = furnizorul local nu e disponibil
    storage_local_root: str | None = None
    # cont de serviciu Google: conținutul JSON al cheii sau calea fișierului (unul dintre ele)
    google_service_account_json: str | None = None
    google_service_account_file: str | None = None
    # OAuth (client aplicație); refresh token-ul fiecărei organizații se introduce în ecran și se criptează în BD
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    # la câte minute worker-ul reîncearcă încărcările rămase în așteptare / cu eroare (0 = oprit)
    storage_sweep_minutes: int = 10
    # notificările pe e-mail (app/notifications): serverul SMTP vine doar din mediu, fără parole în depozit.
    # `smtp_host` gol = e-mailul e dezactivat (nimic nu se pune în coadă)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    # STARTTLS pe portul 587 (implicit); `smtp_ssl` = TLS direct (de obicei portul 465)
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: int = 20
    # adresa aplicației, pusă în linkurile din mesaje
    app_base_url: str = "http://localhost:8080"
    # la câte minute worker-ul caută evenimente de notificat (0 = trimiterea programată e oprită)
    notifications_tick_minutes: int = 60
    # câte încercări de trimitere (inclusiv prima) înainte ca mesajul să rămână „eșuat”
    notifications_max_attempts: int = 4

    # utilizatorul demonstrativ creat de `python -m app.seed` (doar pentru dezvoltare)
    demo_email: str | None = None
    demo_password: str | None = None

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
