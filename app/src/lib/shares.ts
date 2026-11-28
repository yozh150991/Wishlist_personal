import { supabase, publicOrigin } from './supabase';
import type { Currency, ItemPriority, ItemStatus, ItemVariant } from './types';
import { isScheme } from './appearance';
import { deviceTimeZone } from './zones';
import { isNetworkError } from './errors';
import type { Scheme } from './appearance';
import type { AboutMe } from './aboutRules';

export type Share = {
  id: string;
  owner_id: string;
  source_list_id: string;
  token: string;
  title: string;
  message: string | null;
  hide_prices: boolean;
  allow_reservations: boolean;
  /**
   * Показати гостям цього посилання «Про мене» (ROADMAP 8.10). Необовʼязкове —
   * база до міграції `about_me` поля не має; тоді це «вимкнено».
   */
  show_about?: boolean;
  expires_at: string | null;
  /** IANA-зона власника, у якій рахується «діє до» (ADR-037); null — без зони. */
  expires_tz: string | null;
  revoked_at: string | null;
  view_count: number;
  last_viewed_at: string | null;
  created_at: string;
};

export type ShareWithCount = Share & { share_items: { count: number }[] };

export type ShareInput = {
  listId: string;
  itemIds: string[];
  title: string;
  message?: string | null;
  hidePrices?: boolean;
  allowReservations?: boolean;
  /** Показати гостям «Про мене» (ROADMAP 8.10); усталено — ні. */
  showAbout?: boolean;
  /** День `YYYY-MM-DD`, до кінця якого діє посилання, — за зоною власника. */
  expiresOn?: string | null;
};

/**
 * Посилання для гостей — під `/l/…` (ADR-057). Роздані раніше `/s/…` працюють
 * і далі: застосунок переводить їх на `/l/…` з тим самим токеном (ADR-065).
 */
export function shareUrl(token: string): string {
  return `${publicOrigin.replace(/\/$/, '')}/l/${token}`;
}

/**
 * Створює посилання; якщо просили — одразу вмикає на ньому «Про мене».
 * Дозвіл — окремим записом, після створення: якщо він не пройде, посилання
 * лишається без «Про мене» (безпечний бік), а повернений `show_about: false`
 * каже екрану, що вмикати доведеться ще раз.
 */
export async function createShare(input: ShareInput): Promise<Share> {
  const share = await createShareRow(input);
  if (!input.showAbout) return { ...share, show_about: share.show_about ?? false };
  try {
    await setShareAbout(share.id, true);
    return { ...share, show_about: true };
  } catch {
    return { ...share, show_about: false };
  }
}

/**
 * «Показати гостям „Про мене“» на одному посиланні (ROADMAP 8.10). Пише сам
 * власник через RLS `shares_update_own`; чуже посилання оновлення просто не
 * зачепить — тоді помилка, а не тиша.
 */
export async function setShareAbout(id: string, on: boolean): Promise<void> {
  const { data, error } = await supabase.from('shares').update({ show_about: on }).eq('id', id).select('id');
  if (error) throw error;
  if (!data || data.length === 0) throw new Error('not_found');
}

async function createShareRow(input: ShareInput): Promise<Share> {
  const base = {
    p_list_id: input.listId,
    p_item_ids: input.itemIds,
    p_title: input.title,
    p_message: input.message ?? null,
    p_hide_prices: input.hidePrices ?? false,
    p_allow_reservations: input.allowReservations ?? true,
  };
  const on = input.expiresOn ?? null;
  const tz = on ? deviceTimeZone() : null;

  // Звичайний шлях: дата + зона, момент рахує база (ADR-037).
  if (!on || tz) {
    const { data, error } = await supabase.rpc('create_share', {
      ...base,
      ...(on ? { p_expires_on: on, p_expires_tz: tz } : {}),
    });
    if (!error) return data as Share;
    // PGRST202 — у базі ще стара create_share без p_expires_on: фронтенд
    // уже задеплоєно, а міграцію ще ні (DEPLOY.md, розділ 7).
    const retry = /bad_time_zone/.test(error.message ?? '') || error.code === 'PGRST202';
    if (!on || !retry) throw error;
  }

  // Браузер не назвав зону, база її не знає або ще не вміє зон: кінець дня
  // за годинником пристрою, як до ADR-037. Посилання згасне вчасно, просто
  // гість не побачить назви зони.
  const { data, error } = await supabase.rpc('create_share', {
    ...base,
    p_expires_at: new Date(`${on}T23:59:59`).toISOString(),
  });
  if (error) throw error;
  return data as Share;
}

/** Запасний шлях «Моїх посилань»: без назви списку, якщо сервер не прийме вкладення. */
export async function fetchShares(): Promise<ShareWithCount[]> {
  const { data, error } = await supabase
    .from('shares')
    .select('*, share_items(count)')
    .order('created_at', { ascending: false });
  if (error) throw error;
  return (data ?? []) as ShareWithCount[];
}

/**
 * Посилання з назвою списку, з якого його створено, — для «Моїх посилань» v2.
 * `item_ids` — склад посилання (8.9): з нього картка рахує «Видно N з M».
 * Без вкладення (запасний шлях) — null: тоді «Змінити склад» не пропонуємо.
 */
export type ShareOverview = ShareWithCount & { list_title: string | null; item_ids: string[] | null };

/**
 * Посилання разом із назвою їхнього списку. Список — власника, тож RLS
 * пропускає вкладення так само, як і самі посилання. Якщо сервер вкладення не
 * прийме, картки просто лишаються без назви списку: помилка мережі йде нагору,
 * решта — у запасний `fetchShares()`.
 */
export async function fetchSharesOverview(): Promise<ShareOverview[]> {
  const { data, error } = await supabase
    .from('shares')
    .select('*, share_items(count), members:share_items(item_id), list:lists(title)')
    .order('created_at', { ascending: false });
  if (error) {
    if (isNetworkError(error)) throw error;
    return (await fetchShares()).map((s) => ({ ...s, list_title: null, item_ids: null }));
  }
  type Row = ShareWithCount & { list?: { title: string } | null; members?: { item_id: string }[] | null };
  return ((data ?? []) as Row[]).map(({ list, members, ...s }) => ({
    ...s,
    list_title: list?.title ?? null,
    item_ids: members ? members.map((m) => m.item_id) : null,
  }));
}

/** Живе: не відкликане й термін не минув. Те саме правило, що `live_share` у базі. */
export function isLiveShare(share: { revoked_at: string | null; expires_at: string | null }, now = Date.now()): boolean {
  return !share.revoked_at && (!share.expires_at || Date.parse(share.expires_at) > now);
}

/** Живе посилання списку зі складом — для позначки «Відкрито гостям» і «Додати в посилання» (8.9). */
export type LiveShare = { id: string; title: string; source_list_id: string; item_ids: string[] };

/**
 * Живі посилання власника — усі або одного списку. Лише `shares` і
 * `share_items`: позначка «Відкрито гостям» каже про посилання, а не про
 * гостей чи броні (ADR-040). Токенів у відповіді немає — їх тут не треба.
 */
export async function fetchLiveShares(listId?: string): Promise<LiveShare[]> {
  let query = supabase
    .from('shares')
    .select('id, title, source_list_id, revoked_at, expires_at, members:share_items(item_id)')
    .is('revoked_at', null)
    .order('created_at', { ascending: false });
  if (listId) query = query.eq('source_list_id', listId);
  const { data, error } = await query;
  if (error) throw error;
  type Row = {
    id: string;
    title: string;
    source_list_id: string;
    revoked_at: string | null;
    expires_at: string | null;
    members: { item_id: string }[] | null;
  };
  const now = Date.now();
  return ((data ?? []) as Row[])
    .filter((r) => isLiveShare(r, now))
    .map((r) => ({
      id: r.id,
      title: r.title,
      source_list_id: r.source_list_id,
      item_ids: (r.members ?? []).map((m) => m.item_id),
    }));
}

/**
 * Що гостю можна показати в кожному списку: id актуальних позицій з назвою
 * (ADR-046). Для «Видно N з M» на картках «Моїх посилань» (8.9).
 */
export async function fetchShareableIds(listIds: string[]): Promise<Map<string, Set<string>>> {
  const out = new Map<string, Set<string>>(listIds.map((id) => [id, new Set<string>()]));
  if (listIds.length === 0) return out;
  const PAGE = 1000;
  for (let from = 0; ; from += PAGE) {
    const { data, error } = await supabase
      .from('items')
      .select('id, list_id')
      .in('list_id', listIds)
      .eq('status', 'active')
      .eq('needs_title', false)
      .order('id')
      .range(from, from + PAGE - 1);
    if (error) throw error;
    const rows = (data ?? []) as { id: string; list_id: string }[];
    for (const r of rows) out.get(r.list_id)?.add(r.id);
    if (rows.length < PAGE) return out;
  }
}

/**
 * «Змінити склад» і «Додати в посилання» (8.9): різницею, однією транзакцією.
 * Нічого не повертає. Броні прибраних позицій база знімає сама й мовчки —
 * лише коли позиції вже не видно за жодним живим посиланням списку
 * (ADR-035, CLAUDE.md §3.2); відповідь та сама, є броні чи ні.
 * Помилки: `not_found`, `share_not_live`, `no_items`.
 */
export async function editShareItems(shareId: string, add: string[], remove: string[]): Promise<void> {
  const { error } = await supabase.rpc('edit_share_items', { p_share_id: shareId, p_add: add, p_remove: remove });
  if (error) throw error;
}

/** Відкликання, а не видалення: історія і лічильник переглядів лишаються. */
export async function revokeShare(id: string): Promise<void> {
  const { error } = await supabase
    .from('shares')
    .update({ revoked_at: new Date().toISOString() })
    .eq('id', id);
  if (error) throw error;
}

export async function deleteShare(id: string): Promise<void> {
  const { error } = await supabase.from('shares').delete().eq('id', id);
  if (error) throw error;
}

/**
 * Скільки разів відкривали посилання на цей список — усі, зокрема відкликані й
 * протерміновані. Потрібно видаленню списку в v2 (потік F3): назву рукою
 * просимо ввести, щойно список хтось бачив, — а не за позначками, щоб діалог
 * не видав сюрприз. Це лічильник переглядів самих посилань: його власник і
 * так бачить у «Моїх посиланнях», позначок гостей він не торкається.
 */
export async function fetchListViews(listId: string): Promise<number> {
  const { data, error } = await supabase.from('shares').select('view_count').eq('source_list_id', listId);
  if (error) throw error;
  return ((data ?? []) as { view_count: number | null }[]).reduce((n, r) => n + (r.view_count ?? 0), 0);
}

/* ── Гостьова частина ───────────────────────── */

export type SharedItem = {
  id: string;
  title: string;
  url: string | null;
  price: number | string | null;
  /**
   * Валюта ціни позиції (ADR-051), уже розгорнута сервером: валюта позиції
   * або списку. Необовʼязкова — відповідь до ADR-051 її не мала.
   */
  currency?: Currency;
  quantity: number;
  priority: ItemPriority;
  note: string | null;
  /** Ознаки товару (ADR-030). Від `hide_prices` не залежать — це не ціна. */
  variants: ItemVariant[];
  image_url: string | null;
  status: ItemStatus;
  created_at: string;
  /** Розділ (ADR-036); null — «Інше». */
  section_id: string | null;
  /** Скільки штук узяли всі гості разом; null, коли дивиться власник (ADR-009). */
  taken_qty: number | null;
  /** Скільки взяв саме цей гість (за ключем); null для власника. */
  mine_qty: number | null;
  /**
   * Гостьова v2 (ADR-055): власник змінив назву, посилання чи ціну після того,
   * як цей гість узяв позицію. Приходить лише йому й лише на його позиції.
   */
  changed?: boolean;
  /** Гостьова v2 (ADR-056): цей гість позначив свою бронь «Уже куплено». Лише йому. */
  bought?: boolean;
  /** Спільний збір на позицію (ADR-063). Лише гостям; власник цього поля не отримує ніколи. */
  pool?: GuestPool;
};

/** «Про мене» на гостьовій: лише заповнені поля. */
export type GuestAbout = Partial<Record<keyof AboutMe, string>>;

export type GuestInfo = { code: string; name?: string | null; email?: string | null };

export type SharedList = {
  title: string;
  message: string | null;
  currency: Currency;
  /** Схема власника: гість бачить список у ній (resolveAppearance, правило 3). */
  owner_scheme: Scheme;
  /** Відтінок оформлення списку або null (ADR-034). Назва оформлення гостю не йде. */
  appearance_hue: number | null;
  /** Дата події для шапки гостьової. */
  event_date: string | null;
  /** До коли діє посилання (момент) і в чиїй зоні це рахувати (ADR-037). */
  expires_at: string | null;
  expires_tz: string | null;
  hide_prices: boolean;
  /** Бронювати можна: посилання дозволяє, список не в архіві й дивиться не власник. */
  allow_reservations: boolean;
  /**
   * Список в архіві (ADR-058): гість бачить позиції, але не бронює.
   * Необовʼязкове — база до міграції `archived_no_claims` поля не віддає.
   */
  archived?: boolean;
  /** Подяка власника гостям (ADR-059); лише з `get_guest_list`, null — немає. */
  thanks?: string | null;
  /**
   * «Про мене» власника (ROADMAP 8.10) — лише заповнені поля. Ключа немає
   * зовсім, якщо на цьому посиланні власник його не ввімкнув або профіль
   * порожній.
   */
  about?: GuestAbout;
  viewer_is_owner: boolean;
  /**
   * Ключ гостя впізнано — ось його короткий код. null — ключа немає або він
   * чужий. Гостьова v2 (`get_guest_list`) додає підпис і пошту, які гість
   * вписав сам (ADR-053); v1 їх не отримує й не показує.
   */
  guest: GuestInfo | null;
  /** Розділи зі спільними позиціями, у порядку власника (ADR-036). */
  sections: { id: string; title: string }[];
  /** У ручному порядку власника: розділи, усередині — його порядок, «Інше» в кінці. */
  items: SharedItem[];
};

/**
 * Посилання недоступне — одна відповідь на всі три причини (ADR-035): сервер
 * не каже, чи токен не існував, відкликаний, чи протермінований, і сторінка
 * теж не має цього підтверджувати.
 */
export class GoneError extends Error {
  constructor() {
    super('not_found');
  }
}

function rpcError(error: { message?: string; code?: string } | null): Error {
  const msg = (error?.message || '').toLowerCase();
  if (msg.includes('not_found')) return new GoneError();
  return new Error(error?.message || 'unknown');
}

/**
 * Гостьова v2 (ADR-053): те саме, що `get_shared_list`, плюс підпис і пошта
 * гостя в `guest` — лише для його ключа. Власнику `guest` приходить null.
 */
export async function fetchGuestList(token: string, key: string | null): Promise<SharedList> {
  const { data, error } = await supabase.rpc('get_guest_list', { p_token: token, p_key: key });
  if (error) throw rpcError(error);
  return normalizeShared(data);
}

function normalizeShared(data: unknown): SharedList {
  const list = data as SharedList & { owner_scheme: unknown; appearance_hue: unknown };
  // Старий бекенд або несподіване значення — усталена Шавлія без оформлення,
  // а не зламана сторінка.
  return {
    ...list,
    owner_scheme: isScheme(list.owner_scheme) ? list.owner_scheme : 'sage',
    appearance_hue: typeof list.appearance_hue === 'number' ? list.appearance_hue : null,
    event_date: list.event_date ?? null,
    expires_at: list.expires_at ?? null,
    expires_tz: typeof list.expires_tz === 'string' ? list.expires_tz : null,
    guest: list.guest ?? null,
    about: normalizeAbout(list.about),
    sections: Array.isArray(list.sections) ? list.sections : [],
    items: list.items.map((i) => ({ ...i, section_id: i.section_id ?? null })),
  };
}

/** Лише непорожні рядки; нічого не лишилось — поля немає, як і з бази. */
function normalizeAbout(raw: unknown): GuestAbout | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const src = raw as Record<string, unknown>;
  const out: GuestAbout = {};
  for (const k of ['sizes', 'likes', 'avoid'] as const) {
    const v = src[k];
    if (typeof v === 'string' && v.trim()) out[k] = v;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

export async function registerView(token: string): Promise<void> {
  await supabase.rpc('register_share_view', { p_token: token });
}

export type ClaimResult = { taken_qty: number; mine_qty: number; code: string };

export type ClaimV2Result = ClaimResult & { name: string | null; email: string | null };

/**
 * «Беру» гостьової v2 (ADR-053, ADR-054): як `claimItem`, плюс підпис і пошта
 * гостя. `name` / `email`: null — лишити як є, порожній рядок — прибрати.
 * Помилки `bad_name` і `bad_email` приходять до позначки — тоді її не
 * зроблено. Є пошта й гість не відписався — сервер ставить лист у чергу
 * мовою `locale`.
 */
export async function claimItemV2(
  token: string,
  itemId: string,
  key: string,
  quantity: number,
  name: string | null,
  email: string | null,
  locale: string,
): Promise<ClaimV2Result> {
  const { data, error } = await supabase.rpc('claim_item_v2', {
    p_token: token,
    p_item_id: itemId,
    p_key: key,
    p_quantity: quantity,
    p_name: name,
    p_email: email,
    p_locale: locale,
  });
  if (error) throw rpcError(error);
  return data as ClaimV2Result;
}

export async function releaseClaim(token: string, itemId: string, key: string): Promise<void> {
  const { error } = await supabase.rpc('release_claim', {
    p_token: token,
    p_item_id: itemId,
    p_key: key,
  });
  if (error) throw rpcError(error);
}

/**
 * «Надіслати код на пошту» (ADR-041, п. 4): відповідь однакова, є така адреса
 * в цьому списку чи ні. Ліміт — спільний зі спробами коду.
 */
export async function sendGuestCode(
  token: string,
  email: string,
  locale: string,
): Promise<{ ok: true } | { error: 'too_many_attempts' }> {
  const { data, error } = await supabase.rpc('send_guest_code', { p_token: token, p_email: email, p_locale: locale });
  if (error) throw rpcError(error);
  return data as { ok: true } | { error: 'too_many_attempts' };
}

/**
 * Спільний збір (ADR-063): ім'я організатора, «як скинутися», ціль і скільки
 * обіцяно. `mine` — своя сума учасника; `pledges` — імена й суми, лише
 * організатору.
 *
 * «Отримано» (ROADMAP 8.14): `received` — сума внесків, які організатор
 * позначив отриманими, бачать усі гості посилання; `mine_received` — чи
 * отримано мій внесок. У `pledges` організатору — ще `id` (ним він позначає
 * внесок) і `received`. Без імен і часу для інших гостей.
 */
export type GuestPool = {
  id: string;
  organizer: string;
  instructions: string;
  goal: number | string;
  currency: Currency;
  closed: boolean;
  raised: number | string;
  /** До міграції 8.14 поля немає — тоді 0. */
  received?: number | string;
  count: number;
  mine: number | string | null;
  mine_received?: boolean;
  is_organizer: boolean;
  pledges: PoolPledge[] | null;
};

/** Внесок, як його бачить організатор. */
export type PoolPledge = { id?: string; name: string; amount: number | string; received?: boolean };

export const POOL_NAME_MAX = 60;
export const POOL_TEXT_MAX = 500;

/** Відкрити збір: позиція стає твоєю, як після «Беру». */
export async function startPool(
  token: string,
  itemId: string,
  key: string,
  name: string,
  instructions: string,
  goal: number | null,
  locale: string,
  email: string | null = null,
): Promise<{ code: string; pool_id: string }> {
  const { data, error } = await supabase.rpc('start_pool', {
    p_token: token,
    p_item_id: itemId,
    p_key: key,
    p_name: name,
    p_instructions: instructions,
    p_goal: goal,
    p_email: email,
    p_locale: locale,
  });
  if (error) throw rpcError(error);
  return data as { code: string; pool_id: string };
}

/** Долучитися чи змінити свою суму. */
export async function pledgePool(
  token: string,
  poolId: string,
  key: string,
  name: string,
  amount: number,
  locale: string,
  email: string | null = null,
): Promise<{ code: string }> {
  const { data, error } = await supabase.rpc('pledge_pool', {
    p_token: token,
    p_pool_id: poolId,
    p_key: key,
    p_name: name,
    p_amount: amount,
    p_locale: locale,
    p_email: email,
  });
  if (error) throw rpcError(error);
  return data as { code: string };
}

export async function leavePool(token: string, poolId: string, key: string): Promise<void> {
  const { error } = await supabase.rpc('leave_pool', { p_token: token, p_pool_id: poolId, p_key: key });
  if (error) throw rpcError(error);
}

export async function closePool(token: string, poolId: string, key: string, closed: boolean): Promise<void> {
  const { error } = await supabase.rpc('close_pool', { p_token: token, p_pool_id: poolId, p_key: key, p_closed: closed });
  if (error) throw rpcError(error);
}

/**
 * Організатор позначає внесок отриманим чи знімає позначку (ROADMAP 8.14).
 * Гроші застосунок не перевіряє — це позначка організатора для всіх гостей.
 * Хто не організатор, отримує `not_organizer`; мертве посилання — `not_found`.
 */
export async function setPledgeReceived(
  token: string,
  poolId: string,
  key: string,
  pledgeId: string,
  received: boolean,
): Promise<void> {
  const { error } = await supabase.rpc('set_pledge_received', {
    p_token: token,
    p_pool_id: poolId,
    p_key: key,
    p_pledge_id: pledgeId,
    p_received: received,
  });
  if (error) throw rpcError(error);
}

export async function cancelPool(token: string, poolId: string, key: string): Promise<void> {
  const { error } = await supabase.rpc('cancel_pool', { p_token: token, p_pool_id: poolId, p_key: key });
  if (error) throw rpcError(error);
}

export type ReportReason = 'spam' | 'scam' | 'offensive' | 'illegal' | 'other';
export const REPORT_REASONS: ReportReason[] = ['spam', 'scam', 'offensive', 'illegal', 'other'];
export const REPORT_COMMENT_MAX = 1000;

/**
 * «Поскаржитись» (ADR-061): скарга йде операторові застосунку, не власнику.
 * Помилки: GoneError — посилання мертве; `rate_limited` — забагато скарг.
 */
export async function reportShare(
  token: string,
  reason: ReportReason,
  comment: string | null,
  locale: string,
): Promise<void> {
  const { error } = await supabase.rpc('report_share', {
    p_token: token,
    p_reason: reason,
    p_comment: comment?.trim() || null,
    p_locale: locale,
  });
  if (error) throw rpcError(error);
}

/**
 * Листи про цей список: вимкнути (з посилання в листі) чи ввімкнути знову.
 * Секрет — з адреси листа; відповідь однакова, чи такий секрет є.
 */
export async function setGuestMail(mailToken: string, on: boolean): Promise<void> {
  const { error } = await supabase.rpc('guest_mail_set', { p_mail_token: mailToken, p_on: on });
  if (error) throw rpcError(error);
}

/** «Лишити» після зміни позиції (ADR-055): знімає «Змінено» з броні цього гостя. */
export async function ackClaimChange(token: string, itemId: string, key: string): Promise<void> {
  const { error } = await supabase.rpc('ack_claim_change', { p_token: token, p_item_id: itemId, p_key: key });
  if (error) throw rpcError(error);
}

/**
 * У скількох живих посиланнях стоїть позиція — для попередження власнику
 * перед значущою правкою (ADR-040, п. 2 J). Рахується з `share_items`, а не
 * з позначок: число однакове, взяв хтось позицію чи ні.
 */
export async function countLiveShares(itemId: string): Promise<number> {
  const { data, error } = await supabase
    .from('share_items')
    .select('share_id, shares!inner(revoked_at, expires_at)')
    .eq('item_id', itemId);
  if (error) throw error;
  const now = Date.now();
  return ((data ?? []) as unknown as { shares: { revoked_at: string | null; expires_at: string | null } }[]).filter(
    (r) => !r.shares.revoked_at && (!r.shares.expires_at || Date.parse(r.shares.expires_at) > now),
  ).length;
}

/** «Уже куплено» / «Ще не куплено» на своїй броні (ADR-056). Власник цього не бачить. */
export async function setClaimBought(token: string, itemId: string, key: string, bought: boolean): Promise<void> {
  const { error } = await supabase.rpc('set_claim_bought', {
    p_token: token,
    p_item_id: itemId,
    p_key: key,
    p_bought: bought,
  });
  if (error) throw rpcError(error);
}

export type RedeemResult =
  | { key: string; code: string; claims: number }
  | { error: 'code_not_found' | 'too_many_attempts' };

/**
 * Короткий код переносить позначки на цей пристрій: сервер видає новий ключ
 * тієї самої ідентичності, старий пристрій лишається робочим, код змінюється.
 */
export async function redeemCode(token: string, code: string): Promise<RedeemResult> {
  const { data, error } = await supabase.rpc('redeem_guest_code', { p_token: token, p_code: code });
  if (error) throw rpcError(error);
  return data as RedeemResult;
}

/**
 * Сліпе «скинути позицію» власником (ADR-035): знімає позначки гостей, якщо
 * вони є, і нічого не повертає — ні скільки, ні чи були.
 */
export async function releaseItemClaims(itemId: string): Promise<void> {
  const { error } = await supabase.rpc('release_item_claims', { p_item_id: itemId });
  if (error) throw error;
}
