"""
Гостьові листи (ADR-041, п. 3–4; ADR-054): черга guest_mail → Brevo.

Сервіс wishlist-guestmail будить сигнал із бази (pg_net), а раз на 10 хвилин —
pg_cron. Сигнал не несе даних: усе, що треба для листа, береться тут із черги
secret-ключем. Тож навіть витеклий секрет сигналу дає лише зайву обробку тієї
самої черги.

Що можна й чого не можна (CLAUDE.md §3):
- адреса гостя, токен посилання й секрет відписки не йдуть у лог ніколи —
  лише лічильники;
- ключа гостя в листі немає (ADR-041, п. 3): сервер має лише його хеш;
- тема листа нейтральна — «Ваша бронь у Wishlist»: пошта не приватна, а
  сюрприз має лишитись сюрпризом. Назви позиції й списку — лише в тілі;
- до гостя — на «ви» (README пакета, «Копірайтинг»); про власника — безособово
  («позицію змінено»): ні імені, ні роду.

Види листів: `claim` — на бронь, `code` — код на прохання (ADR-054);
`changed` і `deleted` — власник змінив чи прибрав позицію, яку взяли (потік J),
`reminder` — за 7 днів до свята (P5) (ADR-055); `deleted` з `reason: unshared` —
позицію прибрали з посилання, і гостям її більше не видно (8.9), `thanks` — подяка власника
після свята, раз на список (ADR-059), `pool_join` / `pool_closed` /
`pool_cancel` — спільний збір (ADR-064), `pool_received` — організатор
позначив внесок отриманим (ROADMAP 8.14). Що сказати, для чотирьох останніх
лежить знімком у `details`: сервіс позначок не читає ніколи.
Посилання на список — з посилання, де діяв гість; приховані там ціни не
з'являються й у листі.
"""

import html
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Protocol

import httpx

from .jobs_texts import format_date, format_money

log = logging.getLogger("jobs.guestmail")

LOCALES = ("uk", "pl", "en")

TEXTS: dict[str, dict[str, str]] = {
    "uk": {
        "claim.subject": "Ваша бронь у Wishlist",
        "claim.lead": "«{item}» у списку «{list}» — за вами.",
        "claim.code": "Щоб побачити свої броні на іншому телефоні, введіть код у «Уже маю броні»: {code}",
        "code.subject": "Ваш код для Wishlist",
        "code.lead": "Код для списку «{list}»: {code}",
        "code.how": "Відкрийте список і введіть код у «Уже маю броні» — ваші броні з'являться на тому пристрої.",
        "open": "Відкрити список",
        "why.claim": "Ви вказали цю адресу, коли бронювали. Власник списку її не бачить.",
        "why.code": "Код попросили надіслати на цю адресу. Якщо це не ви — просто видаліть лист.",
        "unsubscribe": "Не надсилати листів про цей список",
        "changed.subject": "Зміни у вашій броні в Wishlist",
        "changed.lead": "Позицію «{item}», яку ви взяли в списку «{list}», змінено.",
        "changed.title": "Назва: {old} → {new}",
        "changed.price": "Ціна: {old} → {new}",
        "changed.url": "Посилання на магазин змінилось.",
        "changed.check": "Перевірте, чи бронь ще актуальна: на сторінці списку її можна лишити або зняти.",
        "deleted.subject": "Зміни у вашій броні в Wishlist",
        "deleted.lead": "Позицію «{item}» прибрано зі списку «{list}». Бронь знято автоматично.",
        "deleted.bought": "Якщо ви вже купили її — нічого страшного: подарунок від цього не гірший.",
        "unshared.lead": "Позиції «{item}» більше немає в списку «{list}», який вам надіслали. Бронь знято автоматично.",
        "deleted.boughtOn": "Ви позначили її купленою {date}. Подарунок усе одно доречний — власник не дізнається, що позиції вже немає, якщо ви не скажете.",
        "reminder.bought": "Уже куплено: {items}.",
        "reminder.subject": "Нагадування від Wishlist",
        "reminder.lead": "До «{list}» — 7 днів, {date}.",
        "reminder.items": "Ви берете: {items}.",
        "thanks.subject": "Подяка у Wishlist",
        "thanks.lead": "Автор списку «{list}» дякує вам:",
        "pool_join.subject": "Новий учасник збору у Wishlist",
        "pool_join.lead": "До вашого збору на «{item}» у списку «{list}» долучилися: {name}, {amount}.",
        "pool_join.total": "Разом обіцяно {raised} з {goal}.",
        "pool_closed.subject": "Збір у Wishlist закрито",
        "pool_closed.lead": "Збір на «{item}» у списку «{list}» закрито — {organizer} купує подарунок.",
        "pool_closed.amount": "Ви обіцяли {amount}.",
        "pool_closed.how": "Як скинутися: {how}",
        "pool_cancel.subject": "Збір у Wishlist скасовано",
        "pool_cancel.cancelled": "Збір на «{item}» у списку «{list}» скасовано. Обіцянка більше не діє — переказувати нічого не треба.",
        "pool_cancel.deleted": "Позицію «{item}» прибрано зі списку «{list}», тож збору на неї більше немає. Переказувати нічого не треба.",
        "pool_cancel.unshared": "Позиції «{item}» більше немає в списку «{list}», тож збору на неї більше немає. Переказувати нічого не треба.",
        "pool_cancel.paid": "Якщо ви вже переказали {amount}, напишіть організатору — {organizer}.",
        "why.pool": "Ви вказали цю адресу, коли долучалися до збору. Власник списку її не бачить.",
        "pool_received.subject": "Ваш внесок у Wishlist отримано",
        "pool_received.lead": "Збір на «{item}» у списку «{list}»: ваш внесок {amount} отримано — так позначив організатор, {organizer}.",
        "pool_received.check": "Застосунок грошей не перевіряє: якщо щось не так, напишіть організатору.",
        "noprice": "не вказана",
    },
    "pl": {
        "claim.subject": "Twoja rezerwacja w Wishlist",
        "claim.lead": "„{item}” z listy „{list}” — jest twoje.",
        "claim.code": "Żeby zobaczyć swoje rezerwacje na innym telefonie, wpisz kod w „Mam już rezerwacje”: {code}",
        "code.subject": "Twój kod do Wishlist",
        "code.lead": "Kod do listy „{list}”: {code}",
        "code.how": "Otwórz listę i wpisz kod w „Mam już rezerwacje” — twoje rezerwacje pojawią się na tym urządzeniu.",
        "open": "Otwórz listę",
        "why.claim": "Ten adres został podany przy rezerwacji. Właściciel listy go nie widzi.",
        "why.code": "Ktoś poprosił o wysłanie kodu na ten adres. Jeśli to nie ty — po prostu usuń tę wiadomość.",
        "unsubscribe": "Nie wysyłaj wiadomości o tej liście",
        "changed.subject": "Zmiany w twojej rezerwacji w Wishlist",
        "changed.lead": "Pozycja „{item}” z listy „{list}”, którą masz zarezerwowaną, została zmieniona.",
        "changed.title": "Nazwa: {old} → {new}",
        "changed.price": "Cena: {old} → {new}",
        "changed.url": "Link do sklepu się zmienił.",
        "changed.check": "Sprawdź, czy rezerwacja jest nadal aktualna: na stronie listy możesz ją zostawić albo zdjąć.",
        "deleted.subject": "Zmiany w twojej rezerwacji w Wishlist",
        "deleted.lead": "Pozycję „{item}” usunięto z listy „{list}”. Rezerwację zdjęto automatycznie.",
        "deleted.bought": "Jeśli prezent jest już kupiony — nic się nie stało, nie jest przez to gorszy.",
        "unshared.lead": "Pozycji „{item}” nie ma już na liście „{list}”, którą ci wysłano. Rezerwację zdjęto automatycznie.",
        "deleted.boughtOn": "Oznaczono ją jako kupioną {date}. Prezent nadal jest trafiony — właściciel nie dowie się, że pozycji już nie ma, jeśli mu nie powiesz.",
        "reminder.bought": "Już kupione: {items}.",
        "reminder.subject": "Przypomnienie od Wishlist",
        "reminder.lead": "Do „{list}” zostało 7 dni — {date}.",
        "reminder.items": "Masz zarezerwowane: {items}.",
        "thanks.subject": "Podziękowanie w Wishlist",
        "thanks.lead": "Autor listy „{list}” dziękuje:",
        "pool_join.subject": "Nowy uczestnik zrzutki w Wishlist",
        "pool_join.lead": "Do Twojej zrzutki na „{item}” z listy „{list}” dołączył(a): {name}, {amount}.",
        "pool_join.total": "Razem obiecano {raised} z {goal}.",
        "pool_closed.subject": "Zrzutka w Wishlist zamknięta",
        "pool_closed.lead": "Zrzutka na „{item}” z listy „{list}” jest zamknięta — {organizer} kupuje prezent.",
        "pool_closed.amount": "Obiecano przez Ciebie: {amount}.",
        "pool_closed.how": "Jak się dołożyć: {how}",
        "pool_cancel.subject": "Zrzutka w Wishlist anulowana",
        "pool_cancel.cancelled": "Zrzutka na „{item}” z listy „{list}” została anulowana. Obietnica już nie obowiązuje — nie trzeba nic przelewać.",
        "pool_cancel.deleted": "Pozycja „{item}” zniknęła z listy „{list}”, więc zrzutki już nie ma. Nie trzeba nic przelewać.",
        "pool_cancel.unshared": "Pozycji „{item}” nie ma już na liście „{list}”, więc zrzutki już nie ma. Nie trzeba nic przelewać.",
        "pool_cancel.paid": "Jeśli już przelano {amount}, napisz do organizatora — {organizer}.",
        "why.pool": "Ten adres podano przy dołączaniu do zrzutki. Właściciel listy go nie widzi.",
        "pool_received.subject": "Twoja wpłata w Wishlist dotarła",
        "pool_received.lead": "Zrzutka na „{item}” z listy „{list}”: Twoja wpłata {amount} dotarła — tak zaznaczył organizator, {organizer}.",
        "pool_received.check": "Aplikacja nie sprawdza pieniędzy: jeśli coś się nie zgadza, napisz do organizatora.",
        "noprice": "nie podana",
    },
    "en": {
        "claim.subject": "Your pick on Wishlist",
        "claim.lead": "“{item}” on “{list}” is yours.",
        "claim.code": "To see your picks on another phone, enter this code under “I already have picks”: {code}",
        "code.subject": "Your Wishlist code",
        "code.lead": "Code for “{list}”: {code}",
        "code.how": "Open the list and enter the code under “I already have picks” — your picks will appear on that device.",
        "open": "Open the list",
        "why.claim": "You gave this address when you picked an item. The list's owner can't see it.",
        "why.code": "Someone asked for the code to be sent to this address. If it wasn't you, just delete this email.",
        "unsubscribe": "Stop emails about this list",
        "changed.subject": "Changes to your pick on Wishlist",
        "changed.lead": "“{item}”, which you picked on “{list}”, has been changed.",
        "changed.title": "Name: {old} → {new}",
        "changed.price": "Price: {old} → {new}",
        "changed.url": "The shop link has changed.",
        "changed.check": "Check whether your pick still makes sense: on the list page you can keep it or release it.",
        "deleted.subject": "Changes to your pick on Wishlist",
        "deleted.lead": "“{item}” was removed from “{list}”. Your pick was released automatically.",
        "deleted.bought": "If you've already bought it, no harm done — the gift is just as good.",
        "unshared.lead": "“{item}” is no longer on “{list}”, the list you were sent. Your pick was released automatically.",
        "deleted.boughtOn": "You marked it as bought on {date}. The gift still fits — the owner won't know the item is gone unless you say so.",
        "reminder.bought": "Already bought: {items}.",
        "reminder.subject": "A reminder from Wishlist",
        "reminder.lead": "“{list}” is 7 days away — {date}.",
        "reminder.items": "You're taking: {items}.",
        "thanks.subject": "A thank-you on Wishlist",
        "thanks.lead": "The author of “{list}” says thank you:",
        "pool_join.subject": "Someone joined your collection on Wishlist",
        "pool_join.lead": "Someone joined your collection for “{item}” on “{list}”: {name}, {amount}.",
        "pool_join.total": "{raised} of {goal} promised so far.",
        "pool_closed.subject": "Collection closed on Wishlist",
        "pool_closed.lead": "The collection for “{item}” on “{list}” is closed — {organizer} is buying the gift.",
        "pool_closed.amount": "You promised {amount}.",
        "pool_closed.how": "How to chip in: {how}",
        "pool_cancel.subject": "Collection cancelled on Wishlist",
        "pool_cancel.cancelled": "The collection for “{item}” on “{list}” was cancelled. Your promise no longer stands — there's nothing to transfer.",
        "pool_cancel.deleted": "“{item}” was removed from “{list}”, so there's no collection for it any more. There's nothing to transfer.",
        "pool_cancel.unshared": "“{item}” is no longer on “{list}”, so there's no collection for it any more. There's nothing to transfer.",
        "pool_cancel.paid": "If you've already sent {amount}, get in touch with the organiser — {organizer}.",
        "why.pool": "You gave this address when joining the collection. The list's owner can't see it.",
        "pool_received.subject": "Your contribution arrived on Wishlist",
        "pool_received.lead": "Collection for “{item}” on “{list}”: your {amount} has arrived — the organiser, {organizer}, marked it as received.",
        "pool_received.check": "The app doesn't check money: if something's off, get in touch with the organiser.",
        "noprice": "not set",
    },
}

#: Скільки разів пробувати Brevo, перш ніж лишити рядок у спокої.
MAX_ATTEMPTS = 5
#: Узятий рядок без відповіді довше за це — вважаємо загубленим.
STALE_AFTER = timedelta(minutes=10)
#: Надіслане й застрягле старше за це — прибираємо.
KEEP_FOR = timedelta(days=30)


def locale_of(value: object) -> str:
    return value if isinstance(value, str) and value in LOCALES else "uk"


def text(key: str, locale: str, **values: object) -> str:
    template = TEXTS[locale_of(locale)].get(key) or TEXTS["uk"][key]
    return template.format(**values)


@dataclass(frozen=True)
class Letter:
    subject: str
    html: str
    text: str


_QUOTES = {"uk": ("«", "»"), "pl": ("„", "”"), "en": ("“", "”")}


def _minor(value: object) -> int | None:
    """Ціна з details (число чи рядок) у мінорних одиницях; ні — None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int((Decimal(str(value)) * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        return None


def _price(value: object, currency: object, locale: str) -> str:
    minor = _minor(value)
    if minor is None:
        return text("noprice", locale)
    return format_money(minor, currency if isinstance(currency, str) else "PLN", locale)


def _day(value: object, locale: str) -> str | None:
    """«25 жовтня» з ISO-дати; щось інше — None."""
    try:
        return format_date(date.fromisoformat(str(value)), locale) if value else None
    except ValueError:
        return None


def change_lines(details: dict | None, locale: str, hide_prices: bool) -> list[str]:
    """Що саме змінилось, рядками; ціна — лише якщо посилання її показує."""
    if not isinstance(details, dict):
        return []
    old = details.get("old") or {}
    new = details.get("new") or {}
    out: list[str] = []
    if old.get("title") != new.get("title") and new.get("title"):
        out.append(text("changed.title", locale, old=old.get("title") or "", new=new.get("title")))
    price_moved = _minor(old.get("price")) != _minor(new.get("price")) or (
        _minor(new.get("price")) is not None and old.get("currency") != new.get("currency")
    )
    if price_moved and not hide_prices:
        out.append(
            text(
                "changed.price",
                locale,
                old=_price(old.get("price"), old.get("currency"), locale),
                new=_price(new.get("price"), new.get("currency"), locale),
            )
        )
    if (old.get("url") or None) != (new.get("url") or None):
        out.append(text("changed.url", locale))
    return out


def _title(details: dict, item: str) -> str:
    """Назва позиції: зі знімка в листі, інакше — поточна."""
    return str(details.get("title") or item or "")


def thanks_lines(details: dict | None) -> list[str]:
    """Подяка власника рядками, без порожніх."""
    message = (details or {}).get("message")
    if not isinstance(message, str):
        return []
    return [line.strip() for line in message.splitlines() if line.strip()]


def render(
    kind: str,
    locale: str,
    *,
    item: str,
    list_title: str,
    code: str,
    url: str,
    unsubscribe: str,
    details: dict | None = None,
    hide_prices: bool = False,
) -> Letter:
    """Лист гостю: бронь, код, зміна, видалення, нагадування чи подяка."""
    locale = locale_of(locale)
    esc = html.escape
    details = details if isinstance(details, dict) else {}
    why = text("why.claim", locale)
    if kind == "claim":
        subject = text("claim.subject", locale)
        lines = [text("claim.lead", locale, item=item, list=list_title), text("claim.code", locale, code=code)]
    elif kind == "changed":
        subject = text("changed.subject", locale)
        lines = [
            text("changed.lead", locale, item=item, list=list_title),
            *change_lines(details, locale, hide_prices),
            text("changed.check", locale),
            text("claim.code", locale, code=code),
        ]
    elif kind == "deleted":
        subject = text("deleted.subject", locale)
        bought_on = _day(details.get("bought"), locale)
        # 8.9: власник прибрав позицію з посилання (вона лишилась у його списку,
        # але гостям її вже не видно) — той самий лист, інший перший рядок.
        lead = "unshared.lead" if details.get("reason") == "unshared" else "deleted.lead"
        lines = [
            text(lead, locale, item=str(details.get("title") or item), list=list_title),
            text("deleted.boughtOn", locale, date=bought_on) if bought_on else text("deleted.bought", locale),
        ]
    elif kind == "reminder":
        subject = text("reminder.subject", locale)
        left, right = _QUOTES[locale]

        def quoted(key: str) -> str:
            return ", ".join(f"{left}{t}{right}" for t in details.get(key) or [] if t)

        when = details.get("event_date")
        lines = [
            text("reminder.lead", locale, list=list_title, date=_day(when, locale) or str(when or "")),
            text("reminder.items", locale, items=quoted("items")),
        ]
        if quoted("bought"):
            lines.append(text("reminder.bought", locale, items=quoted("bought")))
        lines.append(text("claim.code", locale, code=code))
    elif kind == "pool_join":
        subject = text("pool_join.subject", locale)
        cur = details.get("currency")
        lines = [
            text("pool_join.lead", locale, item=_title(details, item), list=list_title,
                 name=str(details.get("name") or ""), amount=_price(details.get("amount"), cur, locale)),
            text("pool_join.total", locale, raised=_price(details.get("raised"), cur, locale),
                 goal=_price(details.get("goal"), cur, locale)),
        ]
        why = text("why.claim", locale)
    elif kind == "pool_closed":
        subject = text("pool_closed.subject", locale)
        cur = details.get("currency")
        lines = [
            text("pool_closed.lead", locale, item=_title(details, item), list=list_title,
                 organizer=str(details.get("organizer") or "")),
            text("pool_closed.amount", locale, amount=_price(details.get("amount"), cur, locale)),
            *[text("pool_closed.how", locale, how=line) if i == 0 else line
              for i, line in enumerate(thanks_lines({"message": details.get("instructions")}))],
        ]
        why = text("why.pool", locale)
    elif kind == "pool_cancel":
        subject = text("pool_cancel.subject", locale)
        reason = details.get("reason")
        key = (
            "pool_cancel.deleted"
            if reason == "deleted"
            else "pool_cancel.unshared" if reason == "unshared" else "pool_cancel.cancelled"
        )
        lines = [
            text(key, locale, item=_title(details, item), list=list_title),
            text("pool_cancel.paid", locale, amount=_price(details.get("amount"), details.get("currency"), locale),
                 organizer=str(details.get("organizer") or "")),
        ]
        why = text("why.pool", locale)
    elif kind == "pool_received":
        # ROADMAP 8.14: організатор позначив внесок учасника отриманим.
        subject = text("pool_received.subject", locale)
        lines = [
            text("pool_received.lead", locale, item=_title(details, item), list=list_title,
                 amount=_price(details.get("amount"), details.get("currency"), locale),
                 organizer=str(details.get("organizer") or "")),
            text("pool_received.check", locale),
        ]
        why = text("why.pool", locale)
    elif kind == "thanks":
        # Текст власника — як є, рядками; HTML екранується нижче, як і решта.
        subject = text("thanks.subject", locale)
        lines = [text("thanks.lead", locale, list=list_title), *thanks_lines(details)]
    else:
        subject = text("code.subject", locale)
        lines = [text("code.lead", locale, list=list_title, code=code), text("code.how", locale)]
        why = text("why.code", locale)
    open_label = text("open", locale)
    unsub_label = text("unsubscribe", locale)

    paragraphs = "".join(f"<p>{esc(line)}</p>" for line in lines)
    html_body = (
        f'<!doctype html><html lang="{locale}"><head><meta charset="utf-8"><title>{esc(subject)}</title></head>'
        f'<body style="font-family:system-ui,sans-serif;font-size:15px;line-height:1.5">{paragraphs}'
        f'<p><a href="{esc(url)}">{esc(open_label)}</a></p>'
        f'<hr><p><small>{esc(why)}<br><a href="{esc(unsubscribe)}">{esc(unsub_label)}</a></small></p>'
        "</body></html>"
    )
    text_body = "\n\n".join(lines) + f"\n\n{open_label}: {url}\n\n—\n{why}\n{unsub_label}: {unsubscribe}\n"
    return Letter(subject, html_body, text_body)


# ── База ─────────────────────────────────────


def _when(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    locale: str
    attempts: int
    item: str | None
    token: str | None
    list_title: str | None
    share_live: bool
    email: str | None
    mail_off: bool
    code: str | None
    mail_token: str | None
    details: dict | None = None
    hide_prices: bool = False

    @staticmethod
    def from_row(row: dict, now: datetime) -> "Job":
        item = row.get("item") or {}
        share = row.get("share") or {}
        identity = row.get("identity") or {}
        expires = _when(share.get("expires_at"))
        live = bool(share) and not share.get("revoked_at") and (expires is None or expires > now)
        return Job(
            id=row["id"],
            kind=row["kind"],
            locale=locale_of(row.get("locale")),
            attempts=int(row.get("attempts") or 0),
            item=item.get("title"),
            token=share.get("token"),
            list_title=share.get("title"),
            share_live=live,
            email=identity.get("email"),
            mail_off=bool(identity.get("mail_off")),
            code=identity.get("short_code"),
            mail_token=identity.get("mail_token"),
            details=row.get("details") if isinstance(row.get("details"), dict) else None,
            hide_prices=bool(share.get("hide_prices")),
        )


class GuestMailStore:
    """
    PostgREST із secret-ключем. Торкається лише guest_mail (читає, бере,
    позначає, прибирає); з ідентичності й посилання — лише те, що йде в лист.
    """

    SELECT = (
        "id,kind,locale,attempts,details,"
        "item:items(title),"
        "share:shares(token,title,revoked_at,expires_at,hide_prices),"
        "identity:guest_identities(email,mail_off,short_code,mail_token)"
    )

    def __init__(self, supabase_url: str, secret_key: str, client: httpx.AsyncClient):
        self._base = f"{supabase_url.rstrip('/')}/rest/v1"
        self._headers = {"apikey": secret_key}
        self._client = client

    @staticmethod
    def _free(now: datetime) -> str:
        return f"(locked_at.is.null,locked_at.lt.{(now - STALE_AFTER).isoformat()})"

    async def due(self, limit: int, now: datetime) -> list[dict]:
        res = await self._client.get(
            f"{self._base}/guest_mail",
            headers=self._headers,
            params={
                "select": self.SELECT,
                "sent_at": "is.null",
                "attempts": f"lt.{MAX_ATTEMPTS}",
                "or": self._free(now),
                "order": "created_at.asc",
                "limit": str(limit),
            },
        )
        if res.status_code in (401, 403):
            log.error("PostgREST відхилив ключ (%s): перевір SUPABASE_SECRET_KEY", res.status_code)
        res.raise_for_status()
        return res.json()

    async def take(self, job_id: str, now: datetime) -> bool:
        """Узяти рядок собі: друга копія сервісу, що прийшла слідом, його не отримає."""
        res = await self._client.patch(
            f"{self._base}/guest_mail",
            headers={**self._headers, "Prefer": "return=representation"},
            params={"id": f"eq.{job_id}", "sent_at": "is.null", "or": self._free(now), "select": "id"},
            json={"locked_at": now.isoformat()},
        )
        res.raise_for_status()
        return bool(res.json())

    async def done(self, job_id: str, now: datetime, outcome: str) -> None:
        res = await self._client.patch(
            f"{self._base}/guest_mail",
            headers=self._headers,
            params={"id": f"eq.{job_id}"},
            json={"sent_at": now.isoformat(), "outcome": outcome, "locked_at": None},
        )
        res.raise_for_status()

    async def retry(self, job_id: str, attempts: int) -> None:
        res = await self._client.patch(
            f"{self._base}/guest_mail",
            headers=self._headers,
            params={"id": f"eq.{job_id}"},
            json={"attempts": attempts, "locked_at": None},
        )
        res.raise_for_status()

    async def cleanup(self, now: datetime) -> None:
        res = await self._client.delete(
            f"{self._base}/guest_mail",
            headers=self._headers,
            params={"created_at": f"lt.{(now - KEEP_FOR).isoformat()}"},
        )
        res.raise_for_status()


# ── Обробка черги ────────────────────────────


class StoreLike(Protocol):
    async def due(self, limit: int, now: datetime) -> list[dict]: ...
    async def take(self, job_id: str, now: datetime) -> bool: ...
    async def done(self, job_id: str, now: datetime, outcome: str) -> None: ...
    async def retry(self, job_id: str, attempts: int) -> None: ...
    async def cleanup(self, now: datetime) -> None: ...


class MailerLike(Protocol):
    async def send(self, to: str, subject: str, html: str, text: str, tag: str = ...) -> bool: ...


def skip_reason(job: Job) -> str | None:
    """Чому листа не буде — або None, якщо його треба надіслати."""
    if not job.email:
        return "no_email"
    if job.kind != "code" and job.mail_off:
        return "unsubscribed"
    if not job.share_live or not job.token:
        return "share_gone"
    if job.kind in ("claim", "changed") and not job.item:
        return "item_gone"
    if not job.code or not job.mail_token:
        return "identity_gone"
    if job.kind == "changed" and not change_lines(job.details, job.locale, job.hide_prices):
        # Змінилась лише прихована ціна — гостю нема що сказати.
        return "nothing_visible"
    if job.kind == "deleted" and not (job.details or {}).get("title"):
        return "nothing_visible"
    if job.kind == "reminder" and not (job.details or {}).get("items"):
        return "nothing_visible"
    if job.kind == "thanks" and not thanks_lines(job.details):
        return "nothing_visible"
    if job.kind.startswith("pool_") and not (job.details or {}).get("title"):
        return "nothing_visible"
    if job.kind == "pool_join" and not (job.details or {}).get("name"):
        return "nothing_visible"
    return None


async def process(store: StoreLike, mailer: MailerLike, origin: str, now: datetime, limit: int = 50) -> dict[str, int]:
    origin = origin.rstrip("/")
    counts = {"sent": 0, "skipped": 0, "failed": 0, "busy": 0}
    for row in await store.due(limit, now):
        job = Job.from_row(row, now)
        if not await store.take(job.id, now):
            counts["busy"] += 1
            continue
        if skip_reason(job):
            await store.done(job.id, now, "skipped")
            counts["skipped"] += 1
            continue
        url = f"{origin}/l/{job.token}"
        letter = render(
            job.kind,
            job.locale,
            item=job.item or "",
            list_title=job.list_title or "",
            code=job.code or "",
            url=url,
            unsubscribe=f"{url}/u/{job.mail_token}",
            details=job.details,
            hide_prices=job.hide_prices,
        )
        if await mailer.send(job.email or "", letter.subject, letter.html, letter.text, tag="wishlist-guest"):
            await store.done(job.id, now, "sent")
            counts["sent"] += 1
        else:
            await store.retry(job.id, job.attempts + 1)
            counts["failed"] += 1
    await store.cleanup(now)
    # Лише лічильники: ні адрес, ні токенів (CLAUDE.md §3.5).
    log.info("guest mail: %s", counts)
    return counts
