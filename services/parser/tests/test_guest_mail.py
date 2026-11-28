"""
Гостьові листи (ADR-054): тексти, правила пропуску, обробка черги, сховище
й відкритий сервіс /wake.

Мережі немає: Brevo й PostgREST заступає respx або підмінні класи. Окремо
стережемо те, що робить відкритий сервіс безпечним: без правильного секрету
нічого не відбувається, запит не несе даних, а в лог не йдуть ні адреси, ні
токени посилань, ні секрети відписки.
"""

import logging
import string
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import guest_mail
from app import mail_main
from app.guest_mail import GuestMailStore, Job, render, skip_reason
from app.jobs_config import JobSettings, job_settings
from app.jobs_mail import Mailer

NOW = datetime(2026, 10, 20, 9, 0, tzinfo=timezone.utc)
ORIGIN = "https://wishlist.example"
SECRET = "wake-secret-0123456789abcdef-0123456789"


def row(**over) -> dict:
    base = {
        "id": "m1",
        "kind": "claim",
        "locale": "uk",
        "attempts": 0,
        "item": {"title": "Кавоварка"},
        "share": {"token": "shareTokenAAAAAAAAAAAAA", "title": "Весілля Олега", "revoked_at": None, "expires_at": None},
        "identity": {"email": "ira@pochta.ua", "mail_off": False, "short_code": "K7M2Q", "mail_token": "mailTokenBBBBBBBBBBBBBB"},
    }
    base.update(over)
    return base


# ── Тексти ───────────────────────────────────


def test_texts_have_the_same_keys_in_every_locale():
    keys = set(guest_mail.TEXTS["uk"])
    for loc in guest_mail.LOCALES:
        assert set(guest_mail.TEXTS[loc]) == keys


def test_placeholders_match_across_locales():
    def fields(s: str) -> set[str]:
        return {f for _, f, _, _ in string.Formatter().parse(s) if f}

    for key, uk in guest_mail.TEXTS["uk"].items():
        for loc in ("pl", "en"):
            assert fields(guest_mail.TEXTS[loc][key]) == fields(uk), (loc, key)


@pytest.mark.parametrize("locale", guest_mail.LOCALES)
@pytest.mark.parametrize("kind", ["claim", "code"])
def test_subject_says_nothing_about_list_or_item(locale, kind):
    letter = render(kind, locale, item="Кавоварка", list_title="Весілля Олега", code="K7M2Q",
                    url=f"{ORIGIN}/l/t", unsubscribe=f"{ORIGIN}/l/t/u/m")
    assert "Кавоварка" not in letter.subject
    assert "Весілля" not in letter.subject
    assert "K7M2Q" not in letter.subject


def test_claim_letter_has_item_list_code_link_and_unsubscribe():
    letter = render("claim", "uk", item="Кавоварка", list_title="Весілля Олега", code="K7M2Q",
                    url=f"{ORIGIN}/l/tok", unsubscribe=f"{ORIGIN}/l/tok/u/mt")
    for part in ("Кавоварка", "Весілля Олега", "K7M2Q", f"{ORIGIN}/l/tok", f"{ORIGIN}/l/tok/u/mt"):
        assert part in letter.text
        assert part in letter.html
    assert "Власник списку її не бачить" in letter.text


def test_html_is_escaped():
    letter = render("claim", "en", item='<script>"x"</script>', list_title="A & B", code="K7M2Q",
                    url=f"{ORIGIN}/l/t", unsubscribe=f"{ORIGIN}/l/t/u/m")
    assert "<script>" not in letter.html
    assert "&lt;script&gt;" in letter.html
    assert "A &amp; B" in letter.html


def test_unknown_locale_falls_back_to_ukrainian():
    assert render("code", "de", item="", list_title="L", code="K7M2Q", url="u", unsubscribe="x").subject == (
        guest_mail.TEXTS["uk"]["code.subject"]
    )


# ── Коли листа не буде ───────────────────────


def test_skip_rules():
    assert skip_reason(Job.from_row(row(), NOW)) is None
    assert skip_reason(Job.from_row(row(identity={**row()["identity"], "email": None}), NOW)) == "no_email"
    assert skip_reason(Job.from_row(row(identity={**row()["identity"], "mail_off": True}), NOW)) == "unsubscribed"
    revoked = row(share={**row()["share"], "revoked_at": "2026-10-19T10:00:00+00:00"})
    assert skip_reason(Job.from_row(revoked, NOW)) == "share_gone"
    expired = row(share={**row()["share"], "expires_at": (NOW - timedelta(minutes=1)).isoformat()})
    assert skip_reason(Job.from_row(expired, NOW)) == "share_gone"
    assert skip_reason(Job.from_row(row(item=None), NOW)) == "item_gone"


def test_code_letter_ignores_unsubscribe():
    """Код людина просить сама — відписка від листів списку на нього не діє."""
    job = Job.from_row(row(kind="code", item=None, identity={**row()["identity"], "mail_off": True}), NOW)
    assert skip_reason(job) is None


# ── Обробка черги ────────────────────────────


class FakeStore:
    def __init__(self, rows: list[dict], taken: bool = True):
        self.rows = rows
        self.taken = taken
        self.done_calls: list[tuple[str, str]] = []
        self.retries: list[tuple[str, int]] = []
        self.cleaned = False

    async def due(self, limit, now):
        return self.rows[:limit]

    async def take(self, job_id, now):
        return self.taken

    async def done(self, job_id, now, outcome):
        self.done_calls.append((job_id, outcome))

    async def retry(self, job_id, attempts):
        self.retries.append((job_id, attempts))

    async def cleanup(self, now):
        self.cleaned = True


class FakeMailer:
    def __init__(self, ok: bool = True):
        self.ok = ok
        self.sent: list[dict] = []

    async def send(self, to, subject, html, text, tag="wishlist-notify"):
        self.sent.append({"to": to, "subject": subject, "text": text, "tag": tag})
        return self.ok


@pytest.mark.asyncio
async def test_process_sends_and_marks_done():
    store, mailer = FakeStore([row()]), FakeMailer()
    counts = await guest_mail.process(store, mailer, ORIGIN + "/", NOW)
    assert counts == {"sent": 1, "skipped": 0, "failed": 0, "busy": 0}
    assert store.done_calls == [("m1", "sent")]
    assert mailer.sent[0]["to"] == "ira@pochta.ua"
    assert mailer.sent[0]["tag"] == "wishlist-guest"
    assert f"{ORIGIN}/l/shareTokenAAAAAAAAAAAAA/u/mailTokenBBBBBBBBBBBBBB" in mailer.sent[0]["text"]
    assert store.cleaned


@pytest.mark.asyncio
async def test_process_skips_without_sending():
    store, mailer = FakeStore([row(identity={**row()["identity"], "mail_off": True})]), FakeMailer()
    counts = await guest_mail.process(store, mailer, ORIGIN, NOW)
    assert counts["skipped"] == 1
    assert mailer.sent == []
    assert store.done_calls == [("m1", "skipped")]


@pytest.mark.asyncio
async def test_failed_send_is_retried_later():
    store, mailer = FakeStore([row(attempts=2)]), FakeMailer(ok=False)
    counts = await guest_mail.process(store, mailer, ORIGIN, NOW)
    assert counts["failed"] == 1
    assert store.retries == [("m1", 3)]
    assert store.done_calls == []


@pytest.mark.asyncio
async def test_row_taken_by_another_run_is_left_alone():
    store, mailer = FakeStore([row()], taken=False), FakeMailer()
    counts = await guest_mail.process(store, mailer, ORIGIN, NOW)
    assert counts["busy"] == 1
    assert mailer.sent == []


@pytest.mark.asyncio
async def test_log_has_counts_only(caplog):
    caplog.set_level(logging.INFO, logger="jobs.guestmail")
    logger = logging.getLogger("jobs")
    old = logger.propagate
    logger.propagate = True
    try:
        await guest_mail.process(FakeStore([row()]), FakeMailer(), ORIGIN, NOW)
    finally:
        logger.propagate = old
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "guest mail" in joined  # лог є — і в ньому лише лічильники
    for secret in ("ira@pochta.ua", "shareTokenAAAAAAAAAAAAA", "mailTokenBBBBBBBBBBBBBB", "K7M2Q"):
        assert secret not in joined


# ── Сховище ──────────────────────────────────


@pytest.mark.asyncio
@respx.mock
async def test_store_reads_queue_and_takes_rows_atomically():
    due = respx.get("https://ref.supabase.co/rest/v1/guest_mail").mock(return_value=httpx.Response(200, json=[row()]))
    take = respx.patch("https://ref.supabase.co/rest/v1/guest_mail").mock(return_value=httpx.Response(200, json=[{"id": "m1"}]))
    async with httpx.AsyncClient() as client:
        store = GuestMailStore("https://ref.supabase.co", "sb_secret_x", client)
        assert len(await store.due(50, NOW)) == 1
        assert await store.take("m1", NOW)
    params = due.calls[0].request.url.params
    assert params["sent_at"] == "is.null"
    assert params["attempts"] == f"lt.{guest_mail.MAX_ATTEMPTS}"
    assert due.calls[0].request.headers["apikey"] == "sb_secret_x"
    req = take.calls[0].request
    assert req.url.params["sent_at"] == "is.null"
    assert req.url.params["id"] == "eq.m1"
    assert req.headers["prefer"] == "return=representation"


@pytest.mark.asyncio
@respx.mock
async def test_store_touches_only_the_queue():
    """Сервіс пише лише в guest_mail — ні в ідентичності, ні в позначки."""
    route = respx.route(host="ref.supabase.co").mock(return_value=httpx.Response(200, json=[]))
    async with httpx.AsyncClient() as client:
        store = GuestMailStore("https://ref.supabase.co", "sb_secret_x", client)
        await store.due(5, NOW)
        await store.take("m1", NOW)
        await store.done("m1", NOW, "sent")
        await store.retry("m1", 1)
        await store.cleanup(NOW)
    paths = {c.request.url.path for c in route.calls}
    assert paths == {"/rest/v1/guest_mail"}


@pytest.mark.asyncio
@respx.mock
async def test_mailer_passes_tag():
    route = respx.post("https://api.brevo.com/v3/smtp/email").mock(return_value=httpx.Response(201))
    async with httpx.AsyncClient() as client:
        assert await Mailer("xkeysib-x", "hi@wishlist.example", client).send("a@b.c", "s", "<p>h</p>", "t", tag="wishlist-guest")
    assert b'"wishlist-guest"' in route.calls[0].request.content


# ── Відкритий сервіс /wake ───────────────────


def configure(monkeypatch, **extra):
    env = {
        "SUPABASE_URL": "https://ref.supabase.co",
        "SUPABASE_SECRET_KEY": "sb_secret_x",
        "BREVO_API_KEY": "xkeysib-abc",
        "MAIL_FROM": "hi@wishlist.example",
        "APP_ORIGIN": ORIGIN,
        "GUEST_MAIL_WAKE_SECRET": SECRET,
    }
    env.update(extra)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    job_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_settings():
    yield
    job_settings.cache_clear()


def test_wake_without_or_with_wrong_secret_does_nothing(monkeypatch):
    configure(monkeypatch)
    called = []

    async def fake_process(*a, **k):
        called.append(1)
        return {}

    monkeypatch.setattr(guest_mail, "process", fake_process)
    with TestClient(mail_main.app) as client:
        assert client.post("/wake").status_code == 401
        assert client.post("/wake", headers={"x-wake-secret": "nope"}).status_code == 401
    assert called == []


def test_wake_without_configured_secret_refuses_everyone(monkeypatch):
    configure(monkeypatch, GUEST_MAIL_WAKE_SECRET="")
    with TestClient(mail_main.app) as client:
        assert client.post("/wake", headers={"x-wake-secret": ""}).status_code == 401


def test_wake_with_secret_but_missing_settings_is_503(monkeypatch):
    configure(monkeypatch, BREVO_API_KEY="")
    with TestClient(mail_main.app) as client:
        assert client.post("/wake", headers={"x-wake-secret": SECRET}).status_code == 503


def test_wake_processes_the_queue(monkeypatch):
    configure(monkeypatch)

    async def fake_process(store, mailer, origin, now, limit=50):
        assert origin == ORIGIN
        return {"sent": 2, "skipped": 0, "failed": 0, "busy": 0}

    monkeypatch.setattr(guest_mail, "process", fake_process)
    with TestClient(mail_main.app) as client:
        res = client.post("/wake", headers={"x-wake-secret": SECRET}, json={"anything": "ignored"})
    assert res.status_code == 200
    assert res.json()["sent"] == 2


def test_health_reveals_no_variable_names(monkeypatch):
    configure(monkeypatch, BREVO_API_KEY="")
    with TestClient(mail_main.app) as client:
        body = client.get("/health").json()
    assert body == {"status": "ok", "service": "wishlist-guestmail", "configured": False}


def test_short_wake_secret_is_a_problem():
    cfg = JobSettings(
        supabase_url="https://ref.supabase.co",
        supabase_secret_key="sb_secret_x",
        brevo_api_key="xkeysib-abc",
        mail_from="hi@wishlist.example",
        app_origin=ORIGIN,
        guest_mail_wake_secret="short",
    )
    assert "GUEST_MAIL_WAKE_SECRET" in cfg.guest_mail_problems
    assert "VAPID_PRIVATE_KEY" not in cfg.guest_mail_problems


# ── 5б-2: зміна, видалення, нагадування (ADR-055) ─


CHANGED = {
    "old": {"title": "Кавоварка", "url": "https://shop.ua/a", "price": 900, "currency": "PLN"},
    "new": {"title": "Кавоварка Delonghi", "url": "https://shop.ua/b", "price": "1390.50", "currency": "PLN"},
}


def changed_row(**over) -> dict:
    return row(kind="changed", item={"title": "Кавоварка Delonghi"}, details=CHANGED, **over)


def test_changed_letter_says_what_changed():
    job = Job.from_row(changed_row(), NOW)
    letter = render("changed", "uk", item="Кавоварка Delonghi", list_title="Новосілля", code="K7M2Q",
                    url=f"{ORIGIN}/l/t", unsubscribe=f"{ORIGIN}/l/t/u/m", details=job.details)
    assert "Назва: Кавоварка → Кавоварка Delonghi" in letter.text
    assert "Ціна: 900\u00a0zł → 1\u00a0390,50\u00a0zł" in letter.text
    assert "Посилання на магазин змінилось." in letter.text
    assert "K7M2Q" in letter.text
    assert "Кавоварка" not in letter.subject


def test_changed_letter_hides_prices_when_the_link_does():
    letter = render("changed", "en", item="X", list_title="L", code="K7M2Q", url="u", unsubscribe="x",
                    details=CHANGED, hide_prices=True)
    assert "1,390.50" not in letter.text
    assert "900" not in letter.text
    assert "Name: Кавоварка → Кавоварка Delonghi" in letter.text


def test_only_hidden_price_changed_is_skipped():
    details = {"old": {"title": "A", "url": None, "price": 1, "currency": "PLN"},
               "new": {"title": "A", "url": None, "price": 2, "currency": "PLN"}}
    hidden = row(kind="changed", details=details, share={**row()["share"], "hide_prices": True})
    shown = row(kind="changed", details=details)
    assert skip_reason(Job.from_row(hidden, NOW)) == "nothing_visible"
    assert skip_reason(Job.from_row(shown, NOW)) is None


def test_unsubscribe_applies_to_changes_and_reminders():
    for kind, details in (("changed", CHANGED), ("deleted", {"title": "A"}), ("reminder", {"items": ["A"], "event_date": "2026-10-25"})):
        job = Job.from_row(row(kind=kind, details=details, identity={**row()["identity"], "mail_off": True}), NOW)
        assert skip_reason(job) == "unsubscribed", kind


def test_deleted_letter_uses_the_snapshot_title():
    job = Job.from_row(row(kind="deleted", item=None, details={"title": "Ваза"}), NOW)
    assert skip_reason(job) is None
    letter = render("deleted", "pl", item="", list_title="Nowe mieszkanie", code="K7M2Q", url="u", unsubscribe="x",
                    details=job.details)
    assert "„Ваза”" in letter.text
    assert "zdjęto automatycznie" in letter.text


def test_reminder_lists_items_and_date():
    details = {"event_date": "2026-10-25", "items": ["Келихи", "Плед"]}
    letter = render("reminder", "uk", item="", list_title="Новосілля", code="K7M2Q", url="u", unsubscribe="x",
                    details=details)
    assert "До «Новосілля» — 7 днів, 25 жовтня." in letter.text
    assert "Ви берете: «Келихи», «Плед»." in letter.text
    assert "Новосілля" not in letter.subject
    assert skip_reason(Job.from_row(row(kind="reminder", item=None, details={"items": []}), NOW)) == "nothing_visible"


@pytest.mark.parametrize("locale", guest_mail.LOCALES)
def test_new_letters_render_in_every_locale(locale):
    for kind, details in (("changed", CHANGED), ("deleted", {"title": "A"}), ("reminder", {"items": ["A"], "event_date": "2026-10-25"})):
        letter = render(kind, locale, item="A", list_title="L", code="K7M2Q", url="u", unsubscribe="x", details=details)
        assert letter.subject and letter.text and "{" not in letter.text


@pytest.mark.asyncio
async def test_process_sends_changed_with_details():
    store, mailer = FakeStore([changed_row()]), FakeMailer()
    counts = await guest_mail.process(store, mailer, ORIGIN, NOW)
    assert counts["sent"] == 1
    assert "Кавоварка Delonghi" in mailer.sent[0]["text"]


# ── 5в: куплене (ADR-056) ────────────────────


def test_deleted_after_purchase_says_so():
    letter = render("deleted", "uk", item="", list_title="Ювілей", code="K7M2Q", url="u", unsubscribe="x",
                    details={"title": "Лампа", "bought": "2026-10-03"})
    assert "Ви позначили її купленою 3 жовтня." in letter.text
    assert "нічого страшного" not in letter.text


def test_reminder_names_what_is_bought_and_what_is_left():
    letter = render("reminder", "en", item="", list_title="Party", code="K7M2Q", url="u", unsubscribe="x",
                    details={"event_date": "2026-10-25", "items": ["Lamp"], "bought": ["Cups"]})
    assert "You're taking: “Lamp”." in letter.text
    assert "Already bought: “Cups”." in letter.text
    plain = render("reminder", "en", item="", list_title="Party", code="K7M2Q", url="u", unsubscribe="x",
                   details={"event_date": "2026-10-25", "items": ["Lamp"]})
    assert "Already bought" not in plain.text


# ── 5д: подяка (ADR-059) ─────────────────────


def test_thanks_letter_carries_owner_message():
    letter = render("thanks", "uk", item="", list_title="Річниця", code="K7M2Q", url="https://w.test/l/t",
                    unsubscribe="x", details={"message": "Дякуємо, що були з нами!\n\nДо зустрічі <3"})
    assert "Автор списку «Річниця» дякує вам:" in letter.text
    assert "Дякуємо, що були з нами!" in letter.text and "До зустрічі <3" in letter.text
    # Текст власника не стає розміткою.
    assert "До зустрічі &lt;3" in letter.html
    assert "Річниця" not in letter.subject
    # Код гостю тут ні до чого: свято минуло, бронювати нічого.
    assert "K7M2Q" not in letter.text


def test_thanks_without_text_is_skipped_and_unsubscribe_applies():
    blank = Job.from_row(row(kind="thanks", item=None, details={"message": "  \n "}), NOW)
    assert skip_reason(blank) == "nothing_visible"
    off = Job.from_row(row(kind="thanks", item=None, details={"message": "Дякую"},
                           identity={**row()["identity"], "mail_off": True}), NOW)
    assert skip_reason(off) == "unsubscribed"
    ok = Job.from_row(row(kind="thanks", item=None, details={"message": "Дякую"}), NOW)
    assert skip_reason(ok) is None


@pytest.mark.parametrize("locale", guest_mail.LOCALES)
def test_thanks_renders_in_every_locale(locale):
    letter = render("thanks", locale, item="", list_title="L", code="K7M2Q", url="u", unsubscribe="x",
                    details={"message": "Dzięki"})
    assert letter.subject and "Dzięki" in letter.text and "{" not in letter.text


# ── 7б: листи про збір (ADR-064) ─────────────

POOL = {"title": "Кавоварка", "organizer": "Оля", "instructions": "BLIK на +48 500 000 000\nабо картка", "goal": "400.00",
        "currency": "PLN", "raised": "250.00"}


def test_pool_join_letter_names_participant_and_total():
    letter = render("pool_join", "uk", item="", list_title="Новосілля", code="K7M2Q", url="u", unsubscribe="x",
                    details={**POOL, "name": "Тарас", "amount": "100.00"})
    assert "«Кавоварка»" in letter.text and "«Новосілля»" in letter.text and "Тарас" in letter.text
    assert "100" in letter.text and "250" in letter.text and "400" in letter.text
    assert "Тарас" not in letter.subject and "Кавоварка" not in letter.subject


def test_pool_closed_letter_reminds_amount_and_how():
    letter = render("pool_closed", "uk", item="", list_title="Новосілля", code="K7M2Q", url="u", unsubscribe="x",
                    details={**POOL, "amount": "120.00"})
    assert "Оля купує подарунок" in letter.text
    assert "Ви обіцяли 120" in letter.text
    assert "Як скинутися: BLIK на +48 500 000 000" in letter.text and "або картка" in letter.text


def test_pool_cancel_letter_says_why():
    cancelled = render("pool_cancel", "en", item="", list_title="Party", code="K7M2Q", url="u", unsubscribe="x",
                       details={**POOL, "reason": "cancelled", "amount": "50"})
    assert "was cancelled" in cancelled.text and "Оля" in cancelled.text
    deleted = render("pool_cancel", "pl", item="", list_title="Impreza", code="K7M2Q", url="u", unsubscribe="x",
                     details={**POOL, "reason": "deleted", "amount": "50"})
    assert "zniknęła z listy" in deleted.text


def test_pool_letters_skip_without_snapshot_and_respect_unsubscribe():
    assert skip_reason(Job.from_row(row(kind="pool_join", item=None, details={"name": "Т"}), NOW)) == "nothing_visible"
    assert skip_reason(Job.from_row(row(kind="pool_join", item=None, details={**POOL}), NOW)) == "nothing_visible"
    ok = Job.from_row(row(kind="pool_cancel", item=None, details={**POOL, "reason": "cancelled"}), NOW)
    assert skip_reason(ok) is None
    off = Job.from_row(row(kind="pool_closed", item=None, details={**POOL},
                           identity={**row()["identity"], "mail_off": True}), NOW)
    assert skip_reason(off) == "unsubscribed"


@pytest.mark.parametrize("locale", guest_mail.LOCALES)
@pytest.mark.parametrize("kind", ["pool_join", "pool_closed", "pool_cancel", "pool_received"])
def test_pool_letters_render_in_every_locale(locale, kind):
    letter = render(kind, locale, item="", list_title="L", code="K7M2Q", url="u", unsubscribe="x",
                    details={**POOL, "name": "N", "amount": "10", "reason": "deleted"})
    assert letter.subject and letter.text and "{" not in letter.text


# ── 8.9: позицію прибрали з посилання ────────


def test_unshared_letter_says_item_is_gone_from_the_link():
    job = Job.from_row(row(kind="deleted", item=None, details={"title": "Ваза", "reason": "unshared"}), NOW)
    assert skip_reason(job) is None
    letter = render("deleted", "uk", item="", list_title="Новосілля", code="K7M2Q", url="u", unsubscribe="x",
                    details=job.details)
    assert "Позиції «Ваза» більше немає в списку «Новосілля», який вам надіслали." in letter.text
    assert "Бронь знято автоматично" in letter.text
    # Тема та сама нейтральна, що й для видалення: пошта не приватна.
    assert letter.subject == render("deleted", "uk", item="", list_title="L", code="K", url="u", unsubscribe="x",
                                    details={"title": "A"}).subject
    assert "Ваза" not in letter.subject
    bought = render("deleted", "en", item="", list_title="Party", code="K7M2Q", url="u", unsubscribe="x",
                    details={"title": "Lamp", "reason": "unshared", "bought": "2026-10-03"})
    assert "is no longer on “Party”" in bought.text and "You marked it as bought" in bought.text


def test_pool_cancel_unshared_says_item_is_gone():
    letter = render("pool_cancel", "uk", item="", list_title="Новосілля", code="K7M2Q", url="u", unsubscribe="x",
                    details={**POOL, "reason": "unshared", "amount": "50"})
    assert "Позиції «Кавоварка» більше немає в списку «Новосілля»" in letter.text
    assert "скасовано" not in letter.text


@pytest.mark.parametrize("locale", guest_mail.LOCALES)
def test_unshared_letters_render_in_every_locale(locale):
    for kind in ("deleted", "pool_cancel"):
        letter = render(kind, locale, item="", list_title="L", code="K7M2Q", url="u", unsubscribe="x",
                        details={**POOL, "amount": "10", "reason": "unshared"})
        assert letter.subject and letter.text and "{" not in letter.text


# ── 8.14: внесок отримано ────────────────────


def test_pool_received_letter_names_amount_and_organizer_not_in_subject():
    letter = render("pool_received", "uk", item="", list_title="Новосілля", code="K7M2Q", url="u", unsubscribe="x",
                    details={**POOL, "amount": "120.00", "pool_id": "p1"})
    assert "«Кавоварка»" in letter.text and "«Новосілля»" in letter.text
    assert "120" in letter.text and "Оля" in letter.text
    assert "Кавоварка" not in letter.subject and "Оля" not in letter.subject
    assert "BLIK" not in letter.text
    assert "не перевіряє" in letter.text


def test_pool_received_skips_without_snapshot_and_respects_unsubscribe():
    assert skip_reason(Job.from_row(row(kind="pool_received", item=None, details={"amount": "1"}), NOW)) == "nothing_visible"
    ok = Job.from_row(row(kind="pool_received", item=None, details={**POOL, "amount": "1"}), NOW)
    assert skip_reason(ok) is None
    off = Job.from_row(row(kind="pool_received", item=None, details={**POOL, "amount": "1"},
                           identity={**row()["identity"], "mail_off": True}), NOW)
    assert skip_reason(off) == "unsubscribed"
