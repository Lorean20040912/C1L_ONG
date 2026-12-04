"""Șabloanele mesajelor (română). Fiecare întoarce (subiect, corp)."""

from datetime import date

SIGNATURE = "\n—\nContaHub · notificări automate. Preferințele se schimbă din Administrare → Notificări."


def _fmt(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def _when(due: date, today: date) -> str:
    n = (due - today).days
    if n < 0:
        return f"restantă de {-n} {'zi' if -n == 1 else 'zile'}"
    if n == 0:
        return "scadentă astăzi"
    return f"scadentă peste {n} {'zi' if n == 1 else 'zile'}"


def task_reminder(org: str, title: str, due: date, today: date) -> tuple[str, str]:
    kind = "Sarcină restantă" if due < today else "Sarcină cu termen apropiat"
    return (
        f"[{org}] {kind}: {title}",
        f"Bună ziua,\n\nSarcina „{title}” ({org}) are termen {_fmt(due)} și este {_when(due, today)}."
        f"\nMarcați-o „îndeplinită” în ContaHub (Sarcini și termene) după ce o finalizați.\n{SIGNATURE}",
    )


def calendar_reminder(org: str, form: str, period_from: date, period_to: date, due: date, today: date) -> tuple[str, str]:
    kind = "Declarație restantă" if due < today else "Termen de raportare apropiat"
    return (
        f"[{org}] {kind}: {form} pentru {period_from:%m.%Y}",
        f"Bună ziua,\n\nDeclarația {form} ({org}) pentru perioada {_fmt(period_from)} – {_fmt(period_to)} "
        f"are termen de depunere {_fmt(due)} și este {_when(due, today)}.\n{SIGNATURE}",
    )


def assignment(org: str, title: str, due: date, by: str) -> tuple[str, str]:
    return (
        f"[{org}] Sarcină nouă atribuită: {title}",
        f"Bună ziua,\n\n{by} v-a atribuit sarcina „{title}” ({org}), cu termen {_fmt(due)}.\n{SIGNATURE}",
    )


def digest(org: str, lines: list[str], today: date) -> tuple[str, str]:
    body = "\n".join(f" • {x}" for x in lines)
    return (
        f"[{org}] Rezumat zilnic {_fmt(today)}: {len(lines)} {'element' if len(lines) == 1 else 'elemente'}",
        f"Bună ziua,\n\nRezumatul termenelor și sarcinilor ({org}) la {_fmt(today)}:\n\n{body}\n{SIGNATURE}",
    )


def test_message(org: str, user: str) -> tuple[str, str]:
    return (
        f"[{org}] Mesaj de test ContaHub",
        f"Bună ziua, {user},\n\nAcesta este un mesaj de test: trimiterea notificărilor pe e-mail funcționează.\n{SIGNATURE}",
    )
