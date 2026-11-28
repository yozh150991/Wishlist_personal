# API

Два джерела: RPC-функції Supabase (Postgres) і REST парсера.

## Supabase RPC

### `create_share` — authenticated
```ts
const { data } = await supabase.rpc('create_share', {
  p_list_id: listId,
  p_item_ids: selectedIds,      // uuid[]
  p_title: 'Мій день народження',
  p_message: null,
  p_hide_prices: false,
  p_allow_reservations: true,
  p_expires_on: '2026-12-20',       // день або null — «поки не відкличеш»
  p_expires_tz: 'Europe/Kyiv',      // IANA-зона з браузера власника (ADR-037)
});
// → { id, token, title, expires_at, expires_tz, ... }
// URL для гостя: `${origin}/s/${data.token}`
```
Чужі позиції та позиції з іншого списку мовчки відсіюються (RLS). Чернетки без назви (`items.needs_title`, ADR-046) теж мовчки пропускає тригер `share_items_skip_drafts` — тіло функції не змінилось, v1 про чернетки не знає й помилки не отримує. Порожній масив → помилка `22023`; якщо після відсіву не лишилось жодної позиції — `22023 no_items`, і посилання не створюється (ADR-070).

Термін — **день і зона**, момент рахує база: 23:59:59 того дня за зоною власника (`expires_at`, UTC) плюс сама зона (`expires_tz`). ICU-імена, які дає браузер (`Europe/Kiev`, `Asia/Calcutta`), записуються сучасними. Помилки, обидві `22023`:
- `bad_time_zone` — день без зони або зона, якої база не знає. Клієнт (`lib/shares.ts`) тоді повторює запит зі старим `p_expires_at` — кінцем дня за годинником пристрою, без зони.
- `expires_in_past` — момент уже минув: посилання, мертве з народження, не створюється. Форма перевіряє те саме до відправки.

`p_expires_at` (момент без зони) лишився для вкладок зі старою версією застосунку.

### Гостьова відповідь — тіло `get_shared_list` (внутрішня, ADR-065)
Клієнти кличуть `get_guest_list` (нижче) — вона повертає це тіло плюс підпис гостя, подяку й збори. Сама `get_shared_list` з кроку 9б закрита від `anon`, `authenticated` і `service_role`: її викликає лише `get_guest_list` з правами власника схеми.
```ts
const { data } = await supabase.rpc('get_guest_list', { p_token: token, p_key: guestKey /* або null */ });
```
```jsonc
{
  "title": "Мій день народження",
  "message": null,
  "currency": "PLN",
  "event_date": "2026-06-14",   // дата події списку або null — для шапки гостьової
  "expires_at": "2026-12-20T21:59:59+00:00",   // до коли діє посилання або null
  "expires_tz": "Europe/Kyiv",  // зона власника, у якій показувати термін; null — старе посилання (ADR-037)
  "owner_scheme": "sage",   // схема власника: sage | slyva | polotno | cytrus | nich (ADR-033)
  "appearance_hue": 75,     // відтінок оформлення списку або null (ADR-034)
  "hide_prices": false,
  "allow_reservations": true,   // false, якщо посилання не дозволяє, список в архіві або дивиться власник
  "archived": false,            // список в архіві: позиції видно, бронювати не можна (ADR-058)
  "viewer_is_owner": false,
  "guest": { "code": "7K4M2" },   // ключ упізнано; null — ключа немає або він чужий
  "sections": [{ "id": "…", "title": "Кухня" }],   // лише розділи зі спільними позиціями, у порядку власника (ADR-036)
  "items": [{
    "id": "…", "title": "Навушники", "url": "https://…",
    "price": "399.00", "currency": "PLN",   // валюта ціни позиції, уже розгорнута (ADR-051)
    "quantity": 1, "priority": "high",
    "note": null, "image_url": "https://…", "status": "active",
    "variants": [{ "label": "Розмір", "value": "M" }],   // до 5 пар, ADR-030
    "section_id": "…",       // розділ або null — «Інше»
    "taken_qty": 1,          // скільки взяли всі разом; null, якщо дивиться власник
    "mine_qty": 0            // скільки взяв цей гість; null для власника
  }]
}
```
Помилка одна: `not_found` (код `P0002`) — і для неіснуючого, і для відкликаного, і для протермінованого токена (ADR-035). Відповідь не має підтверджувати, що токен колись існував.

Показуються лише позиції зі `status = 'active'`. При `hide_prices: true` поле `price` повертається як `null` — ціна не їде на клієнт узагалі, не ховається стилями.

`currency` у позиції (ADR-051) — її валюта, а якщо своєї немає, валюта списку; поле верхнього рівня `currency` — валюта списку, як і раніше. Різні валюти гостьова сторінка не складає: «Ще вільно на 1 240 zł + 85 €».

`variants` від `hide_prices` не залежить: розмір і колір — не ціна, і саме заради них гість і дивиться картку.

`appearance_hue` — відтінок оформлення списку (ADR-034); назва оформлення приватна й не віддається. Рампу з відтінку рахує клієнт. `event_date` — дата події списку для шапки гостьової: гість і так запрошений саме на цю подію.

`owner_scheme` — схема смаку власника: гість бачить список у ній (ADR-033). Висока контрастність власника гостю не віддається — це налаштування глядача, а не списку; свою гість вмикає сам. Схема читається щоразу, а не запікається в токен: власник змінив її — наступне відкриття посилання покаже нову.

`expires_at` + `expires_tz` — термін живого посилання. Гість бачить його годинником власника: «Діє до 20 грудня, 23:59 за Києвом» (`lib/zones.ts`), хоч сам у Ванкувері, — бо саме тоді посилання згасне для всіх. Мертве посилання терміну не показує: для нього відповідь та сама `not_found`.

Позиції йдуть у **ручному порядку власника** (ADR-036): розділи за порядком, «Інше» в кінці, усередині — `position`, неупорядковані зверху, новіші першими.

Ні хто, ні коли позначив — у відповіді немає: лише скільки. Виклик із ключем оновлює `last_seen` його ідентичності.

### `register_share_view` — anon + authenticated
```ts
await supabase.rpc('register_share_view', { p_token: token });
```
Викликати один раз на сесію перегляду. Перегляди власника не рахуються.

### Бронь і зняття — `claim_item_v2` / `release_claim` — anon + authenticated
Тіло броні — внутрішня `claim_item` (з кроку 9б без прямого доступу, ADR-065); клієнти кличуть `claim_item_v2`, яка додає підпис і пошту (нижче).
```ts
const { data } = await supabase.rpc('claim_item_v2', {
  p_token: token, p_item_id: itemId, p_key: guestKey, p_quantity: 1,
});
// → { "taken_qty": 1, "mine_qty": 1, "code": "7K4M2", "name": null, "email": null }
await supabase.rpc('release_claim', { p_token: token, p_item_id: itemId, p_key: guestKey });
```
Ключ генерує браузер гостя (`lib/guest.ts`) і зберігає **до** виклику: обірвана відповідь не лишить позначку без власника. Перша позначка з новим ключем тихо створює ідентичність і короткий код. `p_quantity` — підсумкова кількість цього гостя, не приріст; позиція блокується на час перевірки, тож двоє одночасних гостей не візьмуть більше, ніж треба.

Помилки броні: `not_found`, `reservations_disabled`, `owner_cannot_reserve`, `bad_key`, `bad_quantity`, `item_not_in_share`, `not_enough_left` (гонку програно), `list_archived` (список в архіві, ADR-058; зокрема коли гість додає примірники до наявної броні).

`release_claim` повертає `{ "taken_qty": … }` — суму позначок усіх гостей, тож власнику (увійшов і відкрив своє посилання) відповідає `owner_cannot_reserve`, як і бронь (ADR-038). Решта помилок: `not_found`, `item_not_in_share`.

### `get_guest_list` / `claim_item_v2` — anon + authenticated (гостьова v2, ADR-053)
```ts
const { data } = await supabase.rpc('get_guest_list', { p_token: token, p_key: guestKey });
// те саме, що get_shared_list, але guest: { "code": "7K4M2", "name": "Іра", "email": null }
// і thanks: "Дякуємо, що були з нами!" або null — подяка власника (ADR-059), однакова для всіх
// і about: { "sizes": "M / 42 / EU 43", "avoid": "Парфуми" } — «Про мене» власника (ROADMAP 8.10),
//    лише коли на ЦЬОМУ посиланні shares.show_about = true і в профілі щось заповнено

const { data } = await supabase.rpc('claim_item_v2', {
  p_token: token, p_item_id: itemId, p_key: guestKey, p_quantity: 1, p_name: 'Іра', p_email: null,
});
// → { "taken_qty": 1, "mine_qty": 1, "code": "7K4M2", "name": "Іра", "email": null }
```
Обгортки над внутрішніми `get_shared_list` і `claim_item` (ADR-039, п. 10; з ADR-065 клієнтам ці дві недоступні): позначки, гонка, мертве посилання й власник поводяться так само, додаються підпис і пошта гостя. `get_guest_list` віддає їх тільки гостю з ключем цієї ідентичності; власнику на власному посиланні `guest` — `null`. У `claim_item_v2` `p_name` / `p_email`: `null` — лишити як є, `''` — прибрати, інше — записати (пошта — у нижньому регістрі). Перевірка йде **до** позначки: `bad_name` (понад 60 символів чи перенос рядка) і `bad_email` позначки не роблять. Решта помилок — як вище. Перенести тіла в ці функції й видалити внутрішні — окремим рішенням: зараз вони лише закриті.

`about` (ROADMAP 8.10) — лише заповнені поля з `sizes`, `likes`, `avoid`. Без дозволу на цьому посиланні або з порожнім профілем ключа `about` у відповіді **немає зовсім** — не `null` і не порожні рядки. Дозвіл на посиланні A не відкриває профіль через посилання B того самого списку. Мертве посилання — `not_found` ще до читання профілю. Власник на власному посиланні отримує той самий `about`, що й гість. Збирає поле внутрішня `guest_about(shares)` — клієнтам недоступна. У картку для ботів (`get_share_card`) «Про мене» не потрапляє.

### `send_guest_code` / `guest_mail_set` — anon + authenticated (ADR-054)
```ts
const { data } = await supabase.rpc('send_guest_code', { p_token: token, p_email: 'ira@pochta.ua', p_locale: 'uk' });
// → { "ok": true }  або  { "error": "too_many_attempts" }
await supabase.rpc('guest_mail_set', { p_mail_token: mailToken, p_on: false });   // 204, без тіла
```
`send_guest_code` — «Надіслати код на пошту»: ставить у чергу лист із поточним кодом на кожну (до трьох) ідентичність цього списку з такою адресою. Відповідь `{ok:true}` однакова, є адреса в списку чи ні (ADR-041, п. 4). Ліміт — свій: 10 запитів на годину на список (ADR-070); спроб ввести код він не забирає. Відписка на код не діє: його людина просить сама. Помилки: `not_found`, `owner_cannot_reserve`.

`guest_mail_set` — «Не надсилати листів про цей список» (`p_on: false`) і «Повернути листи» (`true`) за секретом із листа `/l/{токен}/u/{mail_token}`. Без ключа гостя й без входу; відповідь однакова, чи такий секрет є.

`claim_item_v2` з ADR-054 приймає ще `p_locale` (мова гостьової): є пошта й гість не відписався — лист на бронь стає в чергу цією мовою. Старий виклик без `p_locale` працює — усталено `uk`.

### `ack_claim_change` — anon + authenticated (ADR-055)
```ts
await supabase.rpc('ack_claim_change', { p_token: token, p_item_id: itemId, p_key: guestKey });   // 204
```
«Лишити» після зміни позиції: знімає `changed_at` з броні цього гостя. `get_guest_list` віддає `changed: true` лише на позиціях, які взяв саме цей гість. Чужий ключ — нічого не змінює. Помилки: `not_found`, `owner_cannot_reserve`, `item_not_in_share`.

### Спільний збір — anon + authenticated (ADR-063)
```ts
await supabase.rpc('start_pool',  { p_token, p_item_id, p_key, p_name: 'Оля', p_instructions: 'BLIK на …', p_goal: null, p_locale: 'uk' });
// → { code, pool_id, taken_qty, mine_qty, name, email }  — збір бере позицію, як «Беру»
await supabase.rpc('pledge_pool', { p_token, p_pool_id, p_key, p_name: 'Тарас', p_amount: 150, p_locale: 'uk', p_email: null });   // → { code }
await supabase.rpc('leave_pool',  { p_token, p_pool_id, p_key });
await supabase.rpc('close_pool',  { p_token, p_pool_id, p_key, p_closed: true });   // лише організатор
await supabase.rpc('cancel_pool', { p_token, p_pool_id, p_key });                   // лише організатор: знімає бронь
await supabase.rpc('set_pledge_received', { p_token, p_pool_id, p_key, p_pledge_id, p_received: true }); // лише організатор (ROADMAP 8.14)
```
`get_guest_list` додає на позицію зі збором `pool`: `{ id, organizer, instructions, goal, currency, closed, raised, count, mine, is_organizer, pledges }` — `mine` лише учаснику, `pledges` (імена й суми) лише організатору. Власник `pool` не отримує ніколи. Пошта учасника (`p_email`, ADR-064) — для листів «збір закрито» й «скасовано»; організатор отримує лист про кожного нового учасника. Помилки: `not_found`, `owner_cannot_reserve`, `bad_key`, `bad_email`, `item_not_in_share`, `pool_single_only`, `bad_goal`, `bad_name`, `bad_instructions`, `bad_amount`, `not_enough_left`, `list_archived`, `pool_not_found`, `pool_closed`, `pool_full` (50 учасників), `not_organizer`. Суму й ціль база спершу округлює до копійок, тож 0,004 — це `bad_amount` / `bad_goal`, а не порушення обмеження. Імена без невидимих символів і керування напрямом тексту (U+200B, U+202E тощо; ZWJ у емодзі можна) — інакше `bad_name`, так само в `claim_item_v2`. `close_pool` з `p_closed: null` нічого не змінює (ADR-070).

**«Отримано» (ROADMAP 8.14).** `set_pledge_received` — організатор позначає внесок отриманим (`p_received: true`) чи знімає позначку (`false`; `null` нічого не змінює); гроші застосунок не перевіряє. `p_pledge_id` — `id` з `pledges`, які бачить лише організатор. Мертве посилання — `not_found`; усім, хто не організатор цього збору (власник списку навіть із чужим ключем, інший гість, гість без ключа чи з ключем не тієї форми, неіснуючий збір), — однакове `not_organizer` (42501), до будь-якого пошуку для власника (ADR-038). Організатору про внесок, якого вже немає, — `pledge_gone`. Закритий збір і архівний список позначати не заважають. Учаснику з поштою — лист `pool_received`, один на внесок у зборі (зняв і поставив знову — другого немає; організатору про себе — ні). У `pool` з `get_guest_list` — ще `received` (сума отриманого, усім гостям посилання) і `mine_received` (мій внесок отримано); у `pledges` організатору — `{ id, name, amount, received }`. Нова сума в `pledge_pool` знімає позначку, та сама — лишає. Власник, як і раніше, поля `pool` не отримує.

### `get_my_gifts` / `attach_guest_key` — authenticated (ADR-062)
```ts
const { data } = await supabase.rpc('get_my_gifts');
// → [{ token, title, event_date, archived, thanks, code,
//      items: [{ id, title, url, price, currency, mine_qty, quantity, bought, changed,
//                pool: { organizer, instructions, goal, currency, closed, raised, received, is_organizer, mine, mine_received } | null }] }]

const { data: ok } = await supabase.rpc('attach_guest_key', { p_token: token, p_key: newKey });
// → true — ключ цього браузера додано до броней акаунта на цьому посиланні; false — їх тут немає
```
«Я дарую»: спершу прив'язує ідентичності з поштою, що збігається з підтвердженою поштою акаунта, потім віддає списки з живим посиланням, де акаунт щось бере. Власні списки — ніколи. `price` — `null`, якщо посилання ховає ціни. `attach_guest_key` — новий пристрій без коду; чужий ключ не перехоплює, власнику — `false`. Помилки: `not_authenticated`, `not_found` (мертве посилання), `bad_key`.

### `report_share` — anon + authenticated (ADR-061)
```ts
await supabase.rpc('report_share', { p_token: token, p_reason: 'scam', p_comment: 'Просять гроші', p_locale: 'uk' });   // 204
```
«Поскаржитись» на гостьовій: скарга операторові застосунку, не власнику. `p_reason` — `spam`, `scam`, `offensive`, `illegal`, `other`; коментар необов'язковий, до 1000 символів (порожній — `null`). Помилки: `not_found` (мертве посилання), `owner_cannot_report`, `bad_reason`, `bad_comment`, `rate_limited` (5 скарг на посилання чи 50 на застосунок за годину).

### `get_share_card` — anon + authenticated (ADR-060)
```ts
// Викликає лише edge-функція app/api/card.ts для ботів месенджерів.
POST /rest/v1/rpc/get_share_card  { "p_token": "…" }
// → { "title": "Різдво в Кракові", "event_date": "2026-12-24", "locale": "pl" } або null
```
Назва посилання, дата події й мова власника — і більше нічого: ні позицій, ні цін, ні позначок. Мертве, відкликане чи неіснуюче посилання — `null`, однаково. Перегляду не рахує, ідентичностей не створює.

Сторінка, яку з цих даних будує `app/api/card.ts` (`GET /api/card?p=l|s&t={токен}`; боти потрапляють сюди переписуванням з `/l/{токен}` і `/s/{токен}`), завжди `200 text/html` із заголовками `Cache-Control: private, no-store`, `Vary: User-Agent` і `X-Robots-Tag: noindex, nofollow, noarchive` — однаково для живого посилання, мертвого, збою бази й зіпсованого токена. У спільний кеш вона не йде: відповідь, призначена боту, не має дістатися людині, яка відкрила ту саму адресу (доповнення до ADR-060).

### `set_claim_bought` — anon + authenticated (ADR-056)
```ts
await supabase.rpc('set_claim_bought', { p_token: token, p_item_id: itemId, p_key: guestKey, p_bought: true });   // 204
```
«Уже куплено» (`p_bought: true`) і «Ще не куплено» (`false`) на броні цього гостя: ставить чи знімає `claims.purchased_at` (повторне «куплено» дату не змінює). `get_guest_list` віддає `bought: true` лише на позиціях, які взяв саме цей гість; статус позиції власника не змінюється. Немає броні чи чужий ключ — нічого не змінює. Помилки: `not_found`, `owner_cannot_reserve`, `item_not_in_share`.

Листи J і нагадування ставлять у чергу внутрішні тригери `items_guest_changed` (після зміни назви, посилання, ціни чи валюти), `items_guest_deleted` (перед видаленням), `claims_guest_released` (зняв бронь — лист про зміну прибирається) і `enqueue_guest_reminders` (щодня з `pg_cron`, `guest-reminders`, 07:05 UTC). Клієнтам вони недоступні.

### `redeem_guest_code` — anon + authenticated
```ts
const { data } = await supabase.rpc('redeem_guest_code', { p_token: token, p_code: '7K4M2' });
// → { "key": "…", "code": "N5F9K", "claims": 2 }  або  { "error": "code_not_found" | "too_many_attempts" }
```
Код переносить позначки на новий пристрій одноразово: сервер видає новий ключ тієї самої ідентичності, старі ключі лишаються робочими, код змінюється. Десять **невдалих** спроб на годину на список (ADR-070): вдалий код і запити «надіслати код» лічильника не чіпають; після десятої невдачі не приймається навіть правильний. Невдача — у тілі відповіді, а не винятком: виняток відкотив би запис спроби.

### `release_item_claims` — authenticated
```ts
await supabase.rpc('release_item_claims', { p_item_id: itemId });   // 204, без тіла
```
Сліпе «скинути позицію» власником: знімає позначки гостей, якщо вони є, і не повертає нічого — ні скільки, ні чи були. Чужа позиція — `not_found`. У інтерфейсі кнопка стоїть на кожній позиції завжди однаково: інакше сама її поява була б індикатором.

### `edit_share_items` — authenticated (8.9)
```ts
await supabase.rpc('edit_share_items', { p_share_id: shareId, p_add: [itemId], p_remove: [] });   // 204, без тіла
```
«Змінити склад» у «Моїх посиланнях» і «Додати в посилання» після нової позиції (`editShareItems` у `lib/shares.ts`). Різницею, а не повним набором, — однією транзакцією: позиція, яку власник тим часом додав деінде, не зникає через старий набір. URL посилання не змінюється; гість бачить новий склад з наступним завантаженням.

`SECURITY INVOKER`: позиції іншого списку й чужі RLS відсіює ще до вставки (`share_items_insert_own`, ADR-070), чернетку мовчки не пускає `share_items_skip_drafts` (ADR-046), повторне додавання — без помилки. Помилки залежать лише від посилання й складу, ніколи від броней:

| Помилка | Коли |
|---|---|
| `not_found` (`P0002`) | посилання немає або воно чуже |
| `share_not_live` (`22023`) | посилання відкликане чи протерміноване |
| `no_items` (`22023`) | після зміни в посиланні не лишилось жодної позиції (як `create_share`) |

Броні прибраної позиції знімає тригер `share_items_unshared` — мовчки, лише коли позиції вже не видно за жодним живим посиланням списку, і з листом гостю через чергу (DATA_MODEL.md, `share_items`). Відповідь власнику однакова, є броні чи ні (CLAUDE.md §3.2). Пряме `delete` з `share_items` (політика `share_items_delete_own`) спрацьовує так само.

### `reorder_items` / `reorder_sections` — authenticated
```ts
await supabase.rpc('reorder_items', { p_list_id: listId, p_section_id: sectionId /* або null */, p_item_ids: ids });
await supabase.rpc('reorder_sections', { p_list_id: listId, p_section_ids: ids });
```
Ставлять розділ і `position` = номер у масиві для кожної переданої позиції (розділу). `SECURITY INVOKER`: чужі рядки RLS відсіює мовчки, і виклик просто нічого не змінює.

### Масові дії — `import_list` / `repeat_list` / `copy_items` / `set_items_status` / `delete_items` — authenticated (ROADMAP 8.26)
```ts
await supabase.rpc('import_list', { p_list_id: newId, p_list, p_sections, p_items });                 // → новий список (рядок lists)
await supabase.rpc('repeat_list', { p_source_list_id, p_list_id: newId, p_list, p_sections, p_items }); // → новий список
await supabase.rpc('copy_items', { p_list_id: targetId, p_items });                                    // → цільовий список
await supabase.rpc('copy_items', { p_list_id: newId, p_items, p_new_list: { title, currency } });      // → новий список
await supabase.rpc('set_items_status', { p_list_id, p_item_ids: ids, p_status: 'gifted' });  // 204
await supabase.rpc('delete_items', { p_list_id, p_item_ids: ids });                          // 204
```
Одна операція — один виклик, тіло — одна транзакція: усе або нічого. Обрив мережі посередині, як і помилка в будь-якій позиції, не лишає жодного рядка. Усі — `SECURITY INVOKER`: RLS, `check`-обмеження й тригери таблиць діють так само, як для одиночних запитів (`items_sync_owner`, `items_check_section`, `items_guest_deleted`…), функції прав не додають.

- **Id нового списку задає клієнт** (`p_list_id` в `import_list` і `repeat_list`; у `copy_items` з `p_new_list` — сам `p_list_id`), один на дію: `newId()` при відкритті аркуша (і на новий файл в імпорті), той самий у кожному повторі. Так повторне натискання після загубленої відповіді не створює другого списку (міграція `20261123065430_bulk_ops_list_id.sql`):
  - списку з цим id немає — створюється;
  - є, і він свій — нічого не створюється й не змінюється вдруге (ні розділів, ні позицій, ні щорічної позначки джерела), відповідь — той самий список, як успіх;
  - id зайнятий чужим списком — `list_id_taken` (`23505`), без запису й без жодних подробиць (ні власника, ні назви, ні рядка з ключем у помилці). Неминучий один біт — «цей uuid зайнятий» — стосується 122-бітного випадкового id, який викликач уже знає, і доступу не дає;
  - не uuid — `22P02` ще до тіла функції; `null` — `bad_payload` (`22023`).
  `lists.id` після створення, як і раніше, незмінний (ADR-038).
- `p_list` — `{ title, description?, currency?, event_date?, repeats_yearly?, appearance_id? }`. Власник — завжди `auth.uid()`; `owner_id` з тіла ігнорується.
- `p_sections` — `[{ key, title, position }]`: `key` — мітка клієнта, на яку посилаються позиції (назва з файлу, `id` розділу-джерела при повторі). Дві однакові мітки — `duplicate_section` (`22023`).
- `p_items` — `[{ title, url?, price?, quantity?, priority?, note?, variants?, image_url?, status?, position?, needs_title?, currency?, price_target?, section_key? }]`. `section_key` без пари в `p_sections` — `section_not_in_list` (`23514`). `id`, `owner_id`, `section_id`, `link_*`, `price_target_set_at`, `price_target_hit_at`, `created_at` з тіла не беруться: стан цілі ставить тригер `items_price_target_state`, як для одиночної вставки (міграція `20261128220000_bulk_ops_price_target.sql`). Валюта, що збігається з валютою списку, приходить уже `null` (ADR-051, `ownCurrency`).
- `import_list` — не більше 1000 позицій (`too_many_items`, `22023`), як `MAX_IMPORT_ITEMS` у `lib/transfer.ts`.
- `repeat_list` — джерело мусить бути списком власника, інакше `list_not_found` (`P0002`) і нічого не створено. Щорічна позначка джерела знімається в тій самій транзакції (ADR-047).
- `copy_items` — у свій список (`p_list_id`) або в новий (поля в `p_new_list`, `p_list_id` — його id). Чужий чи видалений наявний список — `list_not_found`. Розділів не переносить. Копії в **наявний** список ключа ідемпотентності не мають: повтор після загубленої відповіді додасть копії вдруге.
- `set_items_status`, `delete_items` — список мусить бути своїм (`list_not_found`). Позиції, яких у ньому немає (видалені, з іншого списку), пропускаються мовчки: повтор із черги змін ідемпотентний (ADR-029). Позначки гостей (§3.2): статус їх не чіпає зовсім, видалення — лише каскадом і тригером `items_guest_deleted`, що нічого не повертає й не падає. Відповідь власнику однакова, є позначки чи ні (ADR-038, ADR-055).
- `insert_owner_list`, `insert_list_contents` — спільні кроки трьох перших. Застосунок їх напряму не викликає, але `authenticated` має на них `EXECUTE`, бо викликач `SECURITY INVOKER` функції — він (CLAUDE.md §3.4). Прав понад вставку під RLS вони не дають.

### `list_items_page` — authenticated
```ts
const { data } = await supabase.rpc('list_items_page', {
  p_list_id: listId,
  p_sort: 'created_at',        // created_at | title | price | priority
  p_desc: true,
  p_limit: 25,                 // 10 | 25 | 50 | 100
  p_cursor_key: last?.created_at ?? null,
  p_cursor_id: last?.id ?? null,
  p_search: query || null,
  p_status: ['active'],
  p_price_min: null,
  p_price_max: null,
});
```
Повернулося менше `p_limit` рядків → кінець списку. `p_limit` поза переліком, зокрема `null`, — `bad_limit`; `p_sort` поза переліком — `bad_sort`. Пошук — підрядок назви без регістру, буквально: `%`, `_` і `\` у ньому — звичайні символи (ADR-070).

### `search_my_items` — authenticated
```ts
const { data } = await supabase.rpc('search_my_items', {
  p_query: 'зимові свята',     // до 100 символів; слова через пробіл
  p_limit: 51,                 // 1…100; екран просить 51, показує 50
});                            // → items[] (ті самі рядки, що list_items_page)
```
Пошук по всіх своїх списках, разом з архівом (ROADMAP 8.11; `lib/db.ts`, `searchMyItems`). Кожне слово запиту — підрядок хоч одного поля: назви, нотатки, магазину (хост `url` без `www.` або `source_site`) чи ознаки (`variants`: підпис і значення). Поля склеєно переносом рядка, тож слово не зшиває два поля; шлях адреси — не магазин. Регістр і діакритика не важать: обидва боки проходять `lower()` і `translate()` з однією таблицею літер (польські ą/ł/ż…, західноєвропейські наголоси, ї/є/ґ/й, апострофи ’ ‘ ʼ \`) — та сама таблиця в `lib/search.ts` (`FOLD_FROM`/`FOLD_TO`), і тест `search.spec.ts` звіряє їх із міграцією. Розширення `unaccent` не потрібне. `%`, `_` і `\` — звичайні символи (`strpos`, не `LIKE`). Беруться перші 8 слів; порожній запит — порожня відповідь. Порядок: спершу ті, де все знайшлося в назві, далі живі списки перед архівом, далі свіжіше змінені, далі `id`. `p_limit` поза 1…100 чи `null` — `bad_limit`, запит понад 100 символів — `bad_query` (обидва `22023`; поле пошуку має `maxLength` 100).

`SECURITY INVOKER`: чуже відсіюють `items_select_own` і `lists_select_own`, а `owner_id = auth.uid()` у тілі лише дає планувальнику `items_owner_idx`. Позначок гостей не читає. `anon` — `42501`. Перевіряє `supabase/tests/database/33_search_my_items.test.sql`.

### `list_totals` — authenticated
```ts
const { data } = await supabase.rpc('list_totals', { p_list_id: listId });
// → { items_count, active_count, purchased_count, gifted_count,
//     total_price, active_price, items_no_price }
```
Суми — лише позиції у валюті списку (ADR-051); кількості й `items_no_price` — усі позиції. v2 цю функцію не викликає: сума рахується на клієнті (`totalsOf`), з іншими валютами окремими доданками.

### `save_push_subscription` — authenticated
```ts
const json = subscription.toJSON();   // PushSubscription браузера
await supabase.rpc('save_push_subscription', {
  p_endpoint: json.endpoint, p_p256dh: json.keys.p256dh, p_auth: json.keys.auth,
});                                    // 204, без тіла
```
Пристрій для push (ADR-049). `SECURITY DEFINER`: та сама адреса підписки від іншого власника прибирає його рядок — пристрій належить тому, хто ввімкнув push останнім, і наступна людина за пристроєм не отримує чужих сповіщень. Що адреса комусь належала, з відповіді не видно: функція нічого не повертає. Щонайбільше 10 пристроїв на власника — найстаріші відпадають. База перевіряє форму (`check`, `23514`): адреса — `https://` без пробілів і керівних символів, до 1024; `p256dh` — 65 байтів точки P-256 у base64url (`B…`, 87 знаків); `auth` — 16 байтів (22 знаки).

### `forget_push_subscription` — authenticated
```ts
await supabase.rpc('forget_push_subscription', { p_endpoint: subscription.endpoint });   // 204
```
«Вимкнути push тут» і вихід з акаунта. Прибирає лише свій рядок; чужий із тією самою адресою не чіпає й не видає. Напряму ні вставити, ні змінити, ні видалити рядок `push_subscriptions` клієнт не може: адреса підписки — секрет рівня токена, і в тілі запиту вона не осідає в журналах шлюзу API, як осів би фільтр `?endpoint=eq.…`.

### `delete_my_account` — authenticated
```ts
const { data } = await supabase.rpc('delete_my_account', { p_password: password });
// 'deleted' | 'wrong_password' | 'too_many' | 'no_password'
```
Видалення власного акаунта (ADR-072). `SECURITY DEFINER` від `postgres`: звіряє пароль із `auth.users` і видаляє рядок — решту стирає каскад, гостям нічого не надсилається, роздані посилання стають `not_found`. Невдачі — у тілі, не винятком: `wrong_password` (зокрема порожній пароль), `too_many` — п'ять невдалих спроб за годину, після них відмова навіть із правильним паролем; `no_password` — акаунт без пароля (лише Google). Користувача вже немає (відповідь на успішне видалення загубилась) — `P0002 not_found`; клієнт (`lib/account.ts`) вважає це видаленням і виходить лише локально.

### `reserve_item_photo` — authenticated
```ts
const { data: path } = await supabase.rpc('reserve_item_photo', { p_ext: 'webp' });
// '0123456789abcdef0123456789abcdef.webp'
await supabase.storage.from('item-photos').upload(path, blob, { contentType: 'image/webp', upsert: false });
const url = supabase.storage.from('item-photos').getPublicUrl(path).data.publicUrl;   // → items.image_url
```
Адреса для свого фото позиції (ADR-073). `SECURITY DEFINER`: видає 32 випадкові шістнадцяткові символи й розширення (`webp` чи `jpg`, інакше `22023 bad_request`) і записує рядок `item_photos` — лише в таку адресу політика `storage.objects` пускає завантаження, і лише цьому власникові. Ліміти — `P0001 photo_quota` (1000 фото на акаунт) і `P0001 photo_rate` (60 адрес за годину). Стиснення й стирання EXIF — до виклику, у браузері (`lib/photos.ts`). «Відновити з копії» (ROADMAP 8.12) бере адреси так само, по одній на фото, — окремої RPC чи іншого ліміту для відновлення немає: `photo_rate` зупиняє його перед списком, що не вмістився, а повтор докладає решту.

### `item_photo_orphans` / `forget_item_photos` — лише `service_role`
Прибирання своїх фото (ADR-073), викликає `wishlist-jobs` раз на добу. `item_photo_orphans(p_limit)` — адреси, видані понад добу тому, на які не посилається жоден `items.image_url` (будь-якого власника); `forget_item_photos(p_paths)` — забути рядки після того, як файли видалено зі сховища (`DELETE /storage/v1/object/item-photos`, тіло `{"prefixes": [...]}`).

### `forget_all_push_subscriptions` — authenticated
```ts
await supabase.rpc('forget_all_push_subscriptions');   // 204
await supabase.auth.signOut({ scope: 'global' });
```
«Вийти на всіх пристроях» (ADR-074): прибирає всі push-підписки власника й нічого не повертає. Викликається перед глобальним виходом (`lib/auth.tsx`, `signOutEverywhere`).

### `recent_sign_ins` — лише `service_role`
`recent_sign_ins(p_since, p_limit)` → `session_id, user_id, created_at, user_agent, ip` — сесії Supabase Auth, створені після `p_since`, у порядку входу (ADR-074). Читає лише `wishlist-jobs` для листа «вхід із нового пристрою»; IP іде в лист власникові й ніде не зберігається.

### Права на виклик

| Функція | Ролі |
|---|---|
| `create_share`, `list_items_page`, `list_totals` | `authenticated` |
| `get_shared_list`, `register_share_view`, `claim_item`, `release_claim`, `redeem_guest_code`, `get_guest_list`, `claim_item_v2`, `send_guest_code`, `guest_mail_set` | `anon`, `authenticated` |
| `ack_claim_change`, `get_share_card`, `report_share`, `start_pool`, `pledge_pool`, `leave_pool`, `close_pool`, `cancel_pool`, `set_pledge_received` | `anon`, `authenticated` |
| `wake_guest_mail`, `enqueue_guest_mail`, `live_share_of_item`, `enqueue_guest_reminders`, `lists_thanks_mail_trg`, `guest_item_unshared_trg`, `guest_about` | нікому — внутрішні (тригери, гостьові RPC, `pg_cron`) |
| `edit_share_items`, `release_item_claims`, `reorder_items`, `reorder_sections`, `save_push_subscription`, `forget_push_subscription`, `get_my_gifts`, `attach_guest_key`, `delete_my_account`, `reserve_item_photo`, `forget_all_push_subscriptions`, `search_my_items` | `authenticated` |
| `import_list`, `repeat_list`, `copy_items`, `set_items_status`, `delete_items`, `insert_owner_list`, `insert_list_contents` | `authenticated` (ROADMAP 8.26) |
| `item_photo_orphans`, `forget_item_photos`, `recent_sign_ins` | лише `service_role` (`wishlist-jobs`) |
| `gen_share_token` | `authenticated` — лише тому, що її викликає `create_share` з правами викликача; сама даних не читає |

Права задано міграціями `20260910120300_grants.sql` і `20260916220000_revoke_default_function_grants.sql`. Перша відкликала лише `PUBLIC`, і функції власника лишались доступними `anon` через явні гранти Supabase за замовчуванням; друга це закрила. Кожна нова RPC-функція отримує гранти явно й відкликає їх у конкретних ролей (CLAUDE.md §3.4). Таблицю вище перевіряє `supabase/tests/database/01_schema_guards.test.sql`.

## Звичайні запити (через RLS)

CRUD списків і позицій — прямо через PostgREST, RLS усе відсіює:
```ts
await supabase.from('items').insert({ list_id, title, url, price });
await supabase.from('items').update({ status: 'gifted' }).eq('id', id);
await supabase.from('shares').update({ revoked_at: new Date().toISOString() }).eq('id', shareId);
```

Масові дії — не звичайними запитами, а RPC однією транзакцією (вище, «Масові дії», ROADMAP 8.26). До 8.26 тут були запити з фільтром `in` частинами по 100 і створення списку серією запитів із ручним відкотом: обрив посередині лишав половину.

Живі посилання й їхній склад (8.9), `lib/shares.ts` — для позначок «Відкрито гостям» / «Видно гостям», «Додати в посилання» і «Видно N з M» у «Моїх посиланнях»:
```ts
await supabase.from('shares')
  .select('id, title, source_list_id, revoked_at, expires_at, members:share_items(item_id)')
  .is('revoked_at', null).eq('source_list_id', listId);   // термін відсіює браузер
await supabase.from('items').select('id, list_id').in('list_id', listIds)
  .eq('status', 'active').eq('needs_title', false);         // що гостю можна показати — «M»
```
Лише `shares`, `share_items` і `items` власника: позначки кажуть про посилання, а не про гостей чи броні (ADR-040).

Оформлення списку (ADR-034) — теж звичайними запитами, `lib/appearances.ts`:
```ts
await supabase.from('appearances').select('id, owner_id, name, hue, source, builtin_key, created_at, lists(count)');
await supabase.from('appearances').insert({ owner_id, name, hue, source: 'manual' });
await supabase.from('lists').update({ appearance_id }).eq('id', listId);   // null — без оформлення
```
Вбудовані події видно кожному власникові, змінити чи видалити їх не можна. Посилання на чуже оформлення база відхиляє з `42501`.

Резервна копія (ROADMAP 8.12, `lib/backupZip.ts`) — нових RPC немає. Збирання: `fetchLists`, `fetchAllItems`, `fetchSections`, `fetchAppearances` і `fetch` публічної адреси кожного свого фото (лише з домену нашого сховища). Відновлення: `importList` на кожен список (після злиття 8.26 — RPC `import_list`), `updateList` для архіву й щорічності, якщо вставка їх не взяла, `appearances.insert` для свого оформлення, якого ще немає, і `uploadPhoto` на кожне фото. Скільки фото ще можна завантажити — підказка за своїми ж рядками:
```ts
await supabase.from('item_photos').select('path', { count: 'exact', head: true });                        // квота
await supabase.from('item_photos').select('path', { count: 'exact', head: true }).gt('created_at', hourAgo); // за годину
```

Розділи (ADR-036), `lib/sections.ts`:
```ts
await supabase.from('sections').select('id, list_id, title, position, created_at').eq('list_id', listId);
await supabase.from('sections').insert({ list_id, title, position });   // owner_id ставить тригер
await supabase.from('items').update({ section_id, position: null }).eq('id', itemId);
```
Розділ іншого списку база відхиляє з `section_not_in_list` (`23514`).

Сповіщення (ADR-049), `lib/notifications.ts`:
```ts
await supabase.from('notification_settings').select('*').maybeSingle();          // null — нічого не ввімкнено
await supabase.from('notification_settings')
  .upsert({ owner_id, time_zone: 'Europe/Warsaw', link_push: true }, { onConflict: 'owner_id' });
await supabase.from('push_subscriptions').select('id', { count: 'exact', head: true });   // лише число пристроїв
await supabase.from('push_subscriptions').select('endpoint');   // чи цей пристрій ще на сервері — порівняння в браузері
```
Налаштування й пристрої бачить лише власник. `notification_log` (що вже надіслано) клієнту недоступний зовсім.

«Про мене» (ROADMAP 8.10), `lib/about.ts` і `lib/shares.ts`:
```ts
await supabase.from('profiles').select('about_sizes, about_likes, about_avoid').eq('id', userId).maybeSingle();
await supabase.from('profiles').update({ about_sizes, about_likes, about_avoid }).eq('id', userId);   // '' і пробіли → null
await supabase.from('shares').update({ show_about: true }).eq('id', shareId).select('id');            // дозвіл на одному посиланні
```
Профіль і посилання — лише свої (`profiles_*_own`, `shares_update_own`). Межі: розміри до 120 символів, «що люблю» й «не дарувати» — до 500 (`23514`). «Поділитися» створює посилання через `create_share`, а дозвіл вмикає другим запитом; не пройшов — посилання лишається без «Про мене», і аркуш про це каже.

---

## Parser service (FastAPI)

Base URL: `VITE_PARSER_URL` (env). Автентифікація: `Authorization: Bearer <supabase access token>` — сервіс перевіряє токен запитом `GET /auth/v1/user` до Supabase і кешує результат на 5 хвилин (ADR-018). Жодних секретів у сервісі немає. Перед запитом локально перевіряється лише форма токена (JWT: три частини base64url, до 8 КБ); токен іншої форми відхиляється одразу, без звернення до Supabase.

### `POST /parse`
```json
{ "url": "https://allegro.pl/oferta/..." }
```
**200**
```json
{
  "url": "https://allegro.pl/oferta/...",
  "title": "Sony WH-1000XM5",
  "price": 1299.00,
  "currency": "PLN",
  "image_url": "https://a.allegroimg.com/...",
  "site_name": "allegro.pl",
  "confidence": { "title": "og", "price": "schema", "image": "og" },
  "partial": false
}
```
`partial: true` — щось витягти не вдалося; відсутні поля = `null`. Це **не помилка**: клієнт відкриває форму з тим, що є.

**Помилки**
| Код | Коли |
|---|---|
| `401 missing_token` | немає заголовка `Authorization` або схема не `Bearer` |
| `401 invalid_token` | токен неправильної форми (ADR-023) або Supabase його не прийняв |
| `400 invalid_url` | не http/https, некоректний URL |
| `403 blocked_host` | приватна мережа, localhost, метадані хмари, адреса не резолвиться |
| `422 unsupported_content` | не HTML |
| `429 rate_limited` | > 20 запитів/хв на користувача |
| `502 upstream_forbidden` | магазин відповів 401/403/405/429 — антибот-захист, див. нижче |
| `502 upstream_error` | магазин відповів іншою помилкою або обірвав з'єднання |
| `502 bad_redirect` | редирект без заголовка `Location` |
| `502 too_many_redirects` | понад 5 редиректів |
| `504 upstream_timeout` | магазин не відповів за 8 с |
| `500 supabase_not_configured` | у сервісі не заповнено `SUPABASE_URL` або лишився шаблон |
| `503 auth_unavailable` | Supabase недоступний, токен перевірити нічим |

Код помилки приходить у полі `detail`. Клієнт зіставляє його з ключем словника, тому текст лишається перекладним.

### `GET /health`
```json
{
  "status": "ok",
  "version": "0.1.0",
  "supabase_configured": true,
  "allowed_origins": ["https://wishlist-personal.vercel.app", "http://localhost:5173"],
  "secret_key_present": false
}
```
Без автентифікації. `supabase_configured: false` одразу пояснює `500 supabase_not_configured` на `/parse`; `allowed_origins` показує, звідки дозволено CORS. Секретів тут немає, тож відповідь безпечно відкрита.

`secret_key_present` має бути `false`. `true` означає, що в парсер помилково поклали `SUPABASE_SECRET_KEY`: ключ бази живе лише в закритому `wishlist-jobs` (ADR-012, ADR-048). Сам ключ парсер не читає — лише помічає його й пише помилку в лог при старті. Прибери змінну з сервісу парсера (DEPLOY.md, 9.7).

### Магазини з антибот-захистом

Allegro, Amazon, OLX та інші великі майданчики відмовляють запитам, що не схожі на справжній браузер: перевіряють виконання JS, cookies, TLS-відбиток. Універсальний парсер їх не проходить, і це не налаштовується.

Такі відповіді (401, 403, 405, 429) повертаються як `502` з окремим кодом `upstream_forbidden`, щоб інтерфейс міг сказати «магазин блокує автоматичні запити», а не «щось зламалось». Так само — «успіх» без сторінки: `202 Accepted`, відповідь без `Content-Type` чи порожня не-HTML (так Amazon відповідає з Cloud Run, хоча домашній IP пускає). Справжній не-HTML (PDF, картинка) — і далі `422 unsupported_content`. На компʼютері повідомлення радить кнопку «У вішліст» (ADR-076). Посилання при цьому зберігається — втрачається лише автозаповнення.

У логах Cloud Run парсер пише на рівні INFO хост і статус відмови (`магазин відмовив: host=… status=…`, `магазин не віддав сторінку: …`), ніколи не адресу.

Обхід захисту свідомо не робимо: це гонка, яку сторона з більшими ресурсами виграє завжди. Реальні варіанти для конкретного магазину — його офіційне API (в Allegro таке є, але вимагає реєстрації застосунку й OAuth) або розширення для браузера, яке читає вже відкриту сторінку. Другий шлях у застосунку є — кнопка «У вішліст» для панелі закладок (ADR-076): ті самі загальні джерела, що й тут, але в браузері людини, тож захист від ботів їй не заважає.

### Магазини родини (ROADMAP 8.3)

Живий прогін по справжніх посиланнях — лише вручну, не в CI: сторінки змінюються, а пропуск ботів залежить від IP. Набір — `services/parser/tests/shop-links.txt` («Магазин | адреса»). Два звіти на тому самому наборі:

- `pytest -m live` (з `services/parser`) — серверний парсер; таблиця в `services/parser/live-shops.md`;
- `npm run check:shops` (з `app`, краще з вікном: `HEADED=1`) — кнопка «У вішліст» у справжньому Chromium; таблиця в `app/test-results/shops.md`.

Обидві таблиці переносимо сюди після прогону.

**Українські магазини** додано в набір 16 листопада (Vivat, KSD, Makeup, BI, Bookclub), решту власник дописав 22 листопада; результати — у прогоні 22 листопада нижче.

**Серверний парсер, 27 жовтня 2026** (9 товарів, домашній IP у Польщі):

| Магазин | Назва | Ціна | Валюта | Фото | Звідки | Що з цим |
|---|---|---|---|---|---|---|
| Allegro | — | — | — | — | 403 | захист від ботів; лишається кнопка «У вішліст» |
| Amazon.pl | є | 129,95 | PLN | так | JSON-LD | назва йшла з HTML-сутностями («M&eogon;ska») — виправлено, розкодовуємо. **З Cloud Run Amazon сторінки не дає** (`422` → тепер `upstream_forbidden`): у застосунку — кнопка «У вішліст» |
| OLX | — | — | — | — | 403 | захист від ботів |
| Rozetka | — | — | — | — | 403 | захист від ботів |
| Prom | є | 7257 | UAH | так | JSON-LD | — |
| Empik | є | — | — | так | Open Graph | ціни в розмітці немає; дописати вручну |
| IKEA | є | 4,99 | — | так | назва — JSON-LD, ціна — текст сторінки | ціна з тексту ненадійна; JSON-LD тепер читається й з `lowPrice` та `priceSpecification` — перевірити наступним прогоном |
| Zalando | є | 501 | PLN | так | JSON-LD | — |
| Decathlon | — | — | — | — | 403 | захист від ботів |

Назва — 5 з 9, ціна — 4 з 9 (плюс сумнівна IKEA). Чотири магазини не пускають сервер зовсім; для них на компʼютері — кнопка «У вішліст», на телефоні — чернетка «Потрібна назва», як і раніше. Повторний прогін 28 жовтня після виправлень — те саме.

**Кнопка «У вішліст», 28 жовтня** (`npm run check:shops`, Chromium під керуванням Playwright, з вікном):

| Магазин | Назва | Ціна | Валюта | Фото | Що з цим |
|---|---|---|---|---|---|
| Allegro | — | — | — | — | сторінка перевірки «чи ти не робот» (у вкладці лише «allegro.pl»): браузер під керуванням упізнано — перевірити вручну |
| Amazon.pl | — | — | — | — | те саме («Amazon.pl») — перевірити вручну |
| OLX | є | 650 | PLN | так | працює; сервер — 403 |
| Rozetka | є | 8710 | UAH | так | працює; сервер — 403 |
| Prom | є | 7257 | UAH | так | працює |
| Empik | є | 6599.00 | — | так | працює; валюти сторінка не дає — береться валюта списку |
| IKEA | є | — | — | так | ціни в розмітці немає зовсім; на сторінці — «1 599,-» без знака валюти й копійок, тому ні сервер, ні кнопка її не брали; з 9 листопада «,-» — ознака ціни (сервер і ADR-078) |
| Zalando | — | — | — | — | порожня сторінка в браузері під керуванням — перевірити вручну; сервер дає все |
| Decathlon | не запускався | | | | прогін зупинився на Zalando — виправлено (не serial); сервер — 403 |

**Кнопка вручну у своєму Chrome, 28 жовтня:** Allegro — назва, 49,99 PLN, фото; Zalando — назва, 399 PLN, фото; Amazon — лише назва з `<title>` (з хвостом «: Amazon.pl: …»); Decathlon — лише назва. Розмітки з ціною на Amazon і Decathlon у браузері людини немає — тому ADR-078: ціна й фото з того, що на екрані. Перевірити ще раз після оновлення закладки.

**Кнопка вручну у своєму Chrome, 9 листопада** (версія 0.2.7, кнопку перетягнуто з Налаштувань заново): Amazon — назва, ціна й фото (ADR-078); Decathlon — назва, 2 499 PLN, фото (ADR-078); IKEA — назва, 1 599 PLN, фото («1 599,-», валюта списку).

**Разом (станом на 9 листопада):** кнопкою «У вішліст» усі 9 магазинів дають назву, ціну й фото: OLX, Rozetka, Prom, Empik — під керуванням; Allegro, Zalando, Amazon, Decathlon, IKEA — вручну у своєму Chrome (під керуванням Allegro, Amazon і Zalando показують перевірку «чи ти не робот»). Серверний парсер, тобто додавання за посиланням і на телефоні, — назва 5 з 9 (Amazon лише з домашньої IP, з Cloud Run — `upstream_forbidden`); Allegro, OLX, Rozetka, Decathlon — 403, для них на телефоні лишається чернетка «Потрібна назва».

**Прогін 22 листопада 2026** — 30 товарів, домашній IP у Польщі (набір 8.3: польські й українські магазини).

*Серверний парсер* (`pytest -m live`): **17 з 30 дають назву.** Не пустили сервер 13:

| Магазин | Відповідь | Що з цим |
|---|---|---|
| Allegro, Rozetka, Decathlon, Notino, Mediaexpert, AGD & RTV (euro.com.pl), Yakaboo, Book-ye, Comfy, Allo, EVA | 403 | захист від ботів |
| Makeup | 202 без сторінки | захист від ботів (як Amazon з Cloud Run) |
| OLX | 410 Gone | оголошення зняли — посилання в наборі замінено; сам OLX серверу й так дає 403 |

Посилання Allegro в наборі вело на архівну оферту (`fromInactiveOffer=archived`) — замінено на активну. Окремих правил під ці магазини не пишемо (ROADMAP, «Не робимо»): для них «Заповнити» на сервері дає лише чернетку «Потрібна назва», а назву, ціну й фото бере кнопка «У вішліст», застосунок для Android чи повна Команда на iPhone — усі читають сторінку на пристрої людини. Пам'ятати: це домашній IP; з Cloud Run магазинів, що пускають, може бути менше (Amazon, 27 жовтня).

*Кнопка «У вішліст»* (`npm run check:shops`): **27 з 30 — без зауважень.** Allegro, Amazon.pl і Zalando у браузері під керуванням показали перевірку «чи ти не робот»; **вручну у своєму Chrome всі три пройшли** (власник, 22 листопада).

**Разом (станом на 22 листопада):** на компʼютері кнопка «У вішліст» читає всі 30 магазинів набору; на сервері — 17 з 30.

**iPhone, 10 листопада.** Швидка Команда (ADR-077) передає лише адресу, тож результат — як у серверного парсера: Amazon — усе, Allegro й OLX — лише посилання. Повна Команда для Safari (ADR-079) — код кнопки «У вішліст» на сторінці в Safari: OLX і Allegro — назва, ціна й фото, але 33–39 секунд очікування, які забирає сама дія iOS «Запустити JavaScript на вебсторінці».

### Порядок витягу даних
1. JSON-LD `schema.org/Product` → `name`, `offers.price`, `offers.priceCurrency`, `image`
2. Microdata — лише всередині області товару: `itemscope` з `itemtype` schema.org `Product` або `ProductGroup` (`http://` чи `https://`, зі слешем у кінці й без) → `name`, `image`, `price`, `priceCurrency`
3. OpenGraph: `og:title`, `og:image`, `product:price:amount`, `product:price:currency`
4. Twitter Card
5. `<title>` як остання надія для назви
6. Для ціни — евристика: текст елементів із «price» у `class`, `id` або `data-price`. Текст приймається, лише якщо має десяткову частину з двох цифр, «,-» на місці копійок («1 599,-» — так пише IKEA) або знак валюти поруч — інакше в блок ціни потрапляють сторонні числа на кшталт «IKEA 365+» (ADR-019)

Поле береться, лише якщо має очікуваний тип (ADR-071): `@type` — рядок або масив, `name` — рядок, ціна — рядок або число. Зіпсоване поле магазину не дає `500`, а пропускається, і значення береться з наступного джерела. Ціна — від 0 до 9 999 999 999,99 (межа `numeric(12,2)`); від'ємна («-49,90 zł», «−5»), більша за межу чи нескінченна — `price: null`, `partial: true`. Дефіс усередині слова чи коду товару («X-200») мінусом не вважається.

**Microdata (ROADMAP 8.19).** Властивість належить найближчій області над нею, тому у вкладені `itemscope` парсер не заходить: `name` усередині `Organization`, `BreadcrumbList`, `brand` чи `review` — це назва магазину, розділу, бренду чи відгуку, а не товару. Винятки — лише заради ціни: пропозиція (`Offer`, `AggregateOffer` — `price`, далі `lowPrice`) і варіант групи (`hasVariant`). Усі поля беруться з одного товару — першого на сторінці, що має назву; товар усередині іншого товару (схожі, аксесуари) самостійним не вважається, тож назва не поєднується з ціною сусіда. Якщо області товару немає, microdata не дає ні назви, ні фото — вони беруться з Open Graph і далі; ціну й валюту з першого `itemprop="price"` / `priceCurrency` на такій сторінці парсер бере, як і раніше (недбала розмітка без `itemscope`; так само читає ціну кнопка «У вішліст»). Назва — `content` або текст елемента, ніколи не `href`; фото — `content`, `src` або `href`. Раніше бралися перші `itemprop="name"` та `image` на сторінці, і назвою ставав магазин із шапки, а фото — його логотип.

Перше знайдене значення виграє; джерело пишеться в `confidence`. Значення `heuristic` означає, що ціну взято з тексту сторінки, а не з розмітки — таке варто перевірити оком.

Перед запитом з URL прибираються рекламні параметри (ADR-020), тому у відповіді поле `url` може відрізнятись від надісланого.

### Кодування сторінки (ROADMAP 8.19)

Порядок — як у браузера:

1. BOM на початку сторінки (UTF-8, UTF-16 LE/BE) — сильніший за все; сам BOM у текст не потрапляє.
2. `charset` із заголовка `Content-Type`, якщо це справжнє кодування тексту.
3. `<meta charset="…">` або `<meta http-equiv="Content-Type" content="…; charset=…">` у перших 4 КБ сторінки. Закоментований тег і `content` без `http-equiv="Content-Type"` не рахуються; UTF-16/32 з `<meta>` не приймається (сторінка, де `<meta>` читається побайтно, такою бути не може).
4. UTF-8.

Заголовок сильніший за `<meta>`, коли вони кажуть різне, — так читає сторінку й браузер. Невідома назва кодування (`charset=foo-bar`) — те саме, що відсутня: береться наступне джерело. Те саме для назв, які Python знає, але які не є кодуванням вебсторінки (`hex`, `base64`, `undefined`, `idna`, `punycode`, EBCDIC). Байти, яких в обраному кодуванні немає, стають «�» — помилки `500` кодування не дає за жодного заголовка. Сторінку, обрізану на ліміті 5 МБ посеред багатобайтового символу, парсер читає без цього неповного хвоста.

Раніше читалися лише заголовок і UTF-8: сторінка у windows-1251 чи iso-8859-2 з кодуванням тільки в `<meta>` давала назву з «�», а `charset=foo-bar` — `500`.

### Безпека (SSRF)
- Резолв DNS **до** запиту; відмова, якщо хоча б одна з відповідей DNS — не публічна адреса. Замість переліку окремих прапорів використовується `is_global` — білий список за реєстром IANA, тож нові зарезервовані діапазони відсікаються самі. Крім нього явно блокуються multicast (`224.0.0.0/4`, `ff00::/8`) і `0.0.0.0`, які `is_global` вважає глобальними. Під забороною, зокрема, `127.0.0.0/8`, `10/8`, `172.16/12`, `192.168/16`, `169.254/16` (метадані хмари), `100.64/10` (CGNAT, туди дивляться VPC-конектори), `::1`, `fc00::/7`.
- Редиректи обробляються вручну, кожен новий URL проходить ту саму перевірку, максимум 5 переходів (`PARSER_MAX_REDIRECTS`): магазини на Shopify часто роблять три-чотири.
- Зʼєднання йде на **вже перевірену IP**, а не на hostname: інакше httpx резолвив би DNS удруге, і домен атакуючого міг би віддати публічну адресу на перевірку й приватну — на зʼєднання (DNS rebinding). Заголовок `Host` і TLS SNI лишаються справжнім доменом, тож магазин віддає ту саму сторінку, а сертифікат перевіряється коректно (ADR-026).
- Адреси хоста пробуються по черзі, спершу IPv4: пін на одну адресу позбавив би запит запасних спроб, а вихідного IPv6 у Cloud Run немає.
- IPv6 з вбудованою IPv4 — `::ffff:a.b.c.d`, 6to4 `2002::/16`, NAT64 `64:ff9b::/96`, застарілі IPv4-сумісні `::a.b.c.d` — пропускаються лише тоді, коли вбудована IPv4 теж публічна (ADR-070).
- Заборона схем, крім `http`/`https`.
- Читання потоком із лімітом 5 МБ. Понад ліміт сторінка не відхиляється, а обрізається: мета-теги лежать у `<head>`, тож прочитаного зазвичай достатньо.
- Кеш відповідей 15 хв за нормалізованим URL.

---

## Сервіс фонових задач `wishlist-jobs` (ADR-048)

Закритий сервіс Cloud Run з того самого коду, що й парсер (`APP_MODULE=app.jobs_main:app`). Браузер його не викликає і не знає його адреси. Налаштування — DEPLOY.md, розділ 9.

**Хто викликає.** Лише Cloud Scheduler з ID-токеном (OIDC) облікового запису `wishlist-scheduler`; аудиторія токена — адреса сервісу. Запит без токена чи з токеном без ролі `roles/run.invoker` Cloud Run відхиляє сам — `403` ще до контейнера. Друга лінія в застосунку: без `Authorization: Bearer` — `401 missing_token`.

**Як ходить у базу.** PostgREST із secret-ключем (`sb_secret_…`) лише в заголовку `apikey`, без `Authorization`: нові ключі Supabase — не JWT. Роль — `service_role`, тож RLS не діє; тому сервіс пише вузько:
- перевірка посилань — лише поля `link_*` позиції за її `id` і точка історії ціни в `item_prices` (8.16);
- сповіщення — `notification_log`, `notification_settings.last_sent_at`, `push_subscriptions.last_ok_at` і видалення мертвих підписок.

Пошту й мову власника сервіс читає з Supabase Auth (`GET /auth/v1/admin/users/{id}` тим самим ключем). З `shares` бере лише назву й термін — без токена. Таблиць позначок гостей (`claims`, `guest_*`) він не торкається.

### `POST /jobs/check-links`
Тіла немає. Перевіряє посилання, яким настала черга (ARCHITECTURE, «Перевірка посилань»), і відповідає лічильниками:
```json
{ "ok": 31, "out": 2, "gone": 1, "kept": 9, "deferred": 0, "checked": 43 }
```
| Поле | Що означає |
|---|---|
| `ok` / `out` / `gone` | висновки: сторінка є / товару немає в наявності / сторінки немає (404, 410) |
| `kept` | нічого певного (антибот, 5xx, тайм-аут, заблокований хост): висновок не змінено, записано лише час |
| `deferred` | не встигли за `JOBS_TIME_BUDGET_SECONDS` — підуть наступного запуску |
| `checked` | скільки позицій записано |

Поля з нулем у відповіді відсутні. Адрес, назв і `id` позицій немає ні у відповіді, ні в логах.

Перед перевіркою той самий виклик оновлює курс НБП (ADR-051): `GET https://api.nbp.pl/api/exchangerates/tables/A/?format=json`, рядки `EUR`, `USD`, `UAH` — upsert у `fx_rates`. У відповіді — `"fx_rates": 3` (скільки записано; `0` — НБП не відповів, перевірка посилань іде далі).

**Помилки**
| Код | Коли |
|---|---|
| `401 missing_token` | немає `Authorization: Bearer` (запит дійшов би сюди, лише якщо сервіс розгорнули відкритим) |
| `503 jobs_not_configured` | не задано `SUPABASE_URL` або `SUPABASE_SECRET_KEY`, чи ключ не починається з `sb_secret_` |
| `500` | Supabase відхилив ключ (401/403) чи недоступний; у лозі — «PostgREST відхилив ключ … перевір SUPABASE_SECRET_KEY» |

Тим самим викликом (ADR-073) — прибирання своїх фото без посилань: у відповіді `photos_removed` — скільки файлів стерто. Збій сховища перевірку посилань не зупиняє: `photos_removed: 0`, рядки лишаються до завтра.

**Історія ціни (8.16).** Для кожного висновку `ok` з додатною ціною — точка в `item_prices`: `POST /rest/v1/item_prices?on_conflict=item_id,day` з `Prefer: resolution=merge-duplicates`, тіло `{item_id, day (UTC), price, currency, source: "check", checked_at}` — одна на позицію на день. `out`, `gone`, «нічого певного» й ціна без числа точки не дають. Збій запису точки висновок перевірки не скасовує (у лог — лише назва винятку). Наприкінці виклику — `DELETE /rest/v1/item_prices?day=lt.<сьогодні − 180 днів>`; у відповіді `prices_pruned: 1` (`0` — не вдалося, спробує завтра). Ціни в списку (`items.price`) сервіс, як і раніше, не міняє; стан цілі (`price_target_hit_at`) рахує тригер бази, а не сервіс.

### `POST /jobs/notify`
Тіла немає. Сповіщення власникам (ADR-049; ARCHITECTURE, «Сповіщення власника»). Cloud Scheduler кличе щогодини. Відповідь — лічильники:
```json
{ "events": 4, "push": 1, "email": 1, "quiet": 2, "waiting": 1, "dropped": 0, "push_gone": 1, "brevo_ok": 1 }
```
| Поле | Що означає |
|---|---|
| `events` | скільки нових подій знайдено |
| `push` / `email` | скільком власникам дійшов push / лист (один на все, що назбиралось) |
| `quiet` | власників, у яких зараз 22:00–9:00 — чекають ранку |
| `waiting` | власників, яким надсилали менш ніж 3 год тому — чекають |
| `dropped` | подій, яким не було куди піти (push без пристроїв, пошта не підтверджена) — записані як пропущені |
| `push_gone` | підписок, яких більше немає (404/410) — прибрано |
| `push_blocked` | підписок не на службі push чи зі зіпсованими ключами — запиту не було, прибрано |
| `auth_unavailable` | власників, чию пошту й мову Auth зараз не віддав — чекають наступної години |
| `errors` | власників, на яких щось зламалось (збій бази тощо) — решта не постраждала, їхня черга чекає |
| `brevo_ok` / `brevo_refused` / `brevo_unreachable` | щоденна перевірка ключа Brevo о 03:00 UTC |

Поля з нулем відсутні. Назв, адрес, пошт і `id` немає ні у відповіді, ні в логах.

**Помилки**
| Код | Коли |
|---|---|
| `401 missing_token` | немає `Authorization: Bearer` |
| `503 notify_not_configured` | бракує `SUPABASE_*`, `BREVO_API_KEY`, `VAPID_PRIVATE_KEY`, `MAIL_FROM` чи `APP_ORIGIN` — які саме, показує `/health` |
| `500` | Supabase відхилив ключ чи недоступний |

Подія `target` (8.16) — «Ціна досягла твоєї цілі»: позиція актуальна, сторінка `ok`, `price_target_hit_at` пізніше за `price_target_set_at`, ціна з магазину не вища за ціль у валюті позиції. Привід (`occurrence`) — момент `price_target_hit_at`: те саме падіння вдруге не надсилається; ціна вище цілі й знову вниз — нове. Канали — `target_push` / `target_email`; тиша, об'єднання й журнал — як для решти подій. Про гостей у події нічого немає.

Посилання в push і листах — адреси застосунку: `/lists/…`, `/settings#notifications` (без `?design=` з ADR-065).

**Push** — Web Push: `POST` на адресу підписки з `Authorization: vapid t=<JWT ES256>,k=<публічний ключ>`, `Content-Encoding: aes128gcm`, `TTL: 86400`. Тіло — JSON `{title, body, url, tag}`, зашифроване для браузера (RFC 8291). Адреса — лише https на хостах `fcm.googleapis.com`, `*.push.services.mozilla.com`, `*.push.apple.com`, `*.notify.windows.com`; решта відкидається без запиту.

**Лист** — `POST https://api.brevo.com/v3/smtp/email` з `api-key`, відправник `MAIL_FROM` з ім'ям «Wishlist», тег `wishlist-notify`. Раз на добу — `GET /v3/account`, щоб ключ не згас за 90 днів тиші.


Першим кроком того самого виклику (ADR-074) — вхід із нового пристрою: нові сесії за 3 години, листи й push одразу, без тиші й об'єднання. У відповіді — лічильники `signin_alerts`, `signin_first`, `signin_off`, `signin_nowhere`, `signin_retry`, `signin_errors`; збій цього кроку звичайних сповіщень не зупиняє.
### `GET /health`
```json
{
  "status": "ok", "service": "wishlist-jobs",
  "configured": true, "problems": [],
  "notify_configured": true, "notify_problems": [],
  "brevo": "ok"
}
```
Теж за IAM: без ID-токена — `403` від Cloud Run. Перевірка з консолі — DEPLOY.md, 9.7 і 9.11.

- `problems` — чого бракує перевірці посилань: `SUPABASE_URL` (не `https://…` або лишився шаблон `<project-ref>`) і `SUPABASE_SECRET_KEY` (порожній чи не `sb_secret_…`).
- `notify_problems` — чого бракує сповіщенням: `BREVO_API_KEY` (не `xkeysib-…`), `VAPID_PRIVATE_KEY` (не 43 символи base64url), `MAIL_FROM` (не адреса), `APP_ORIGIN` (не `https://домен`).
- `brevo` — живий виклик `GET /v3/account`: `ok`, `refused` (ключ не той, вимкнений чи заблоковано IP), `unreachable`, `not_configured`.

Назви змінних — без значень. Пробіли й переноси рядка на краях значень і BOM на початку сервіс обрізає сам.

### Змінні оточення
| Змінна | Усталено | Що робить |
|---|---|---|
| `APP_MODULE` | `app.main:app` | для цього сервісу — `app.jobs_main:app` |
| `SUPABASE_URL` | — | адреса проєкту |
| `SUPABASE_SECRET_KEY` | — | з Secret Manager (`wishlist-supabase-secret`), не в `--set-env-vars` |
| `JOBS_BATCH_SIZE` | `50` | розмір партії; запуск бере партію за партією, поки є черга й час |
| `JOBS_TIME_BUDGET_SECONDS` | `300` | межа часу на запуск |
| `JOBS_RECHECK_HOURS` | `20` | не перевіряти частіше |
| `JOBS_HOST_DELAY_SECONDS` | `2` | пауза між сторінками одного магазину |
| `JOBS_CONCURRENCY` | `4` | скільки магазинів одночасно |
| `BREVO_API_KEY` | — | з Secret Manager (`wishlist-brevo-key`), `xkeysib-…` |
| `VAPID_PRIVATE_KEY` | — | з Secret Manager (`wishlist-vapid-private`), пара до `VITE_VAPID_PUBLIC_KEY` у Vercel |
| `MAIL_FROM` | — | підтверджена в Brevo адреса відправника; вона ж — контакт у підписі VAPID (`mailto:`) |
| `APP_ORIGIN` | — | адреса застосунку для посилань у листах, напр. `https://wishlist-personal.vercel.app` |

## Сервіс гостьових листів `wishlist-guestmail` (ADR-054)

Той самий образ (`APP_MODULE=app.mail_main:app`), окремий **відкритий** сервіс Cloud Run: `pg_net` у базі не має Google ID-токена, яким закрито `wishlist-jobs`. Модулі `jobs_*` (перевірка посилань, сповіщення власника) тут не імпортуються.

### `POST /wake`
Заголовок `x-wake-secret` — той самий секрет, що в Supabase Vault (`guest_mail_secret`); порівняння постійного часу. Тіло ігнорується: сигнал не несе даних, що й кому писати — сервіс читає з черги `guest_mail` secret-ключем. Тож витеклий секрет дає лише зайву обробку тієї самої черги.

```
POST /wake
x-wake-secret: <секрет>
→ 200 { "sent": 1, "skipped": 0, "failed": 0, "busy": 0 }
```

- `401 bad_secret` — заголовка немає, він не той, або секрет на сервісі не задано.
- `503 guest_mail_not_configured` — бракує змінних (їхні назви — у журналі сервісу).
- `{"busy": 1}` — черга саме обробляється; другий сигнал нічого не робить.

Що робить: бере до 50 невідправлених рядків (найстаріші першими), кожен — атомарно (`PATCH … sent_at=is.null` з `Prefer: return=representation`), тож дві копії сервісу не надішлють той самий лист. Пропускає (`skipped`): пошти немає, гість відписався (для листа на бронь), посилання відкликане чи протерміноване, позиції немає. Brevo відмовив — `attempts + 1`, після п'ятої спроби рядок лишається в спокої. Наприкінці прибирає рядки, старші за 30 днів. У журнал — лише лічильники: ні адрес, ні токенів, ні секретів відписки.

Види листів: `claim`, `code` (ADR-054), `changed`, `deleted` (з 8.9 — ще й `reason: "unshared"`: позицію прибрали з посилання, лист каже «позиції більше немає в списку, який вам надіслали»), `reminder` (ADR-055), `thanks` (ADR-059, без коду, текст подяки рядками), `pool_join`, `pool_closed`, `pool_cancel` (ADR-064, зміст збору знімком; причина `cancelled`, `deleted` або з 8.9 `unshared`), `pool_received` (ROADMAP 8.14: «ваш внесок отримано» — сума, позиція, організатор; тема «Ваш внесок у Wishlist отримано»). Старий сервіс `unshared` пише як звичайне «прибрано зі списку» / «збір скасовано», тож порядок деплою сервісу й міграції 8.9 не важливий. Для чотирьох останніх зміст — знімком у `details` (з ADR-056 — ще дата покупки для `deleted` і вже куплене для `reminder`); ціна — лише якщо посилання її показує (змінилась лише прихована ціна — `skipped`); відписка діє на все, крім коду. Лист: тема нейтральна («Ваша бронь у Wishlist» / «Ваш код для Wishlist» / «Зміни у вашій броні в Wishlist» / «Нагадування від Wishlist» / «Подяка у Wishlist») — пошта не приватна, а сюрприз має лишитись сюрпризом; у тілі — позиція, список, поточний код, посилання `/l/{токен}` і «Не надсилати листів про цей список» (`/l/{токен}/u/{mail_token}`). Ключа гостя в листі немає (ADR-041, п. 3). До гостя — на «ви».

### `GET /health`
`{ "status": "ok", "service": "wishlist-guestmail", "configured": true }` — без назв змінних: сервіс відкритий.

### Змінні оточення
`APP_MODULE=app.mail_main:app`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `BREVO_API_KEY`, `MAIL_FROM`, `APP_ORIGIN` — як у `wishlist-jobs`, плюс `GUEST_MAIL_WAKE_SECRET` (з Secret Manager, `wishlist-guestmail-wake`, щонайменше 32 символи).
