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


MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]


def salary_reminder(org: str, month: int, year: int) -> tuple[str, str]:
    label = f"{MONTHS[month - 1]} {year}"
    return (
        f"[{org}] Ia-ți salariul pentru {label}",
        f"Bună ziua,\n\nAmintire personală: este vremea să îți încasezi salariul / onorariul pentru {label} de la {org}.{SIGNATURE}",
    )


def event_reminder(
    org: str, title: str, period_from: date, period_to: date, due: date, effective: date, today: date, where: str,
    base_url: str, cumulative: bool = False,
) -> tuple[str, str]:  # fmt: skip
    overdue = effective < today
    kind = "Termen depășit" if overdue else "Termen apropiat"
    shifted = (
        f"\nTermenul nominal ({_fmt(due)}) cade într-o zi nelucrătoare și s-a mutat în prima zi lucrătoare (Codul fiscal, art. 129 pct. 8)."
        if effective != due
        else ""
    )
    cum = "\nPlata se face cumulat, pe perioada de la începutul anului." if cumulative else ""
    link = f"\nDeschideți în ContaHub: {where} — {base_url}" if where else ""
    return (
        f"[{org}] {kind}: {title} pentru {period_from:%m.%Y}",
        f"Bună ziua,\n\n{title} ({org}), perioada {_fmt(period_from)} – {_fmt(period_to)}, "
        f"are termen {_fmt(effective)} și este {_when(effective, today)}.{shifted}{cum}{link}\n{SIGNATURE}",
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
