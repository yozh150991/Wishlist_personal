-- 20261128220000_bulk_ops_price_target.sql — ціль ціни в масових вставках (ROADMAP 8.16 × 8.26).
--
-- Імпорт, «Повторити список» і «Ще хочу» вставляють позиції через
-- insert_list_contents (20261122210328_bulk_ops_rpc.sql), а та бере з payload
-- лише перелічені колонки. `items.price_target` (20261122211448_price_history.sql)
-- з'явилась паралельно, і клієнт уже шле її (`lib/transfer.ts` — імпорт,
-- `copyInput` у `lib/afterEvent.ts` — повтор і копії), але функція її мовчки
-- губила: імпорт експортованого CSV/JSON і копії лишались без цілі.
--
-- Тут — та сама функція з тією самою сигнатурою, безпекою й search_path,
-- лише з `price_target` у переліку колонок. Стан цілі
-- (`price_target_set_at`, `price_target_hit_at`) з payload не береться:
-- його ставить тригер items_price_target_state, як для одиночної вставки.
-- `check` items_price_target_check і numeric(12,2) працюють так само:
-- ціль 0 чи від'ємна — помилка, і вся транзакція відкочується.

create or replace function public.insert_list_contents(
  p_list_id  uuid,
  p_sections jsonb,
  p_items    jsonb
)
returns void
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_map jsonb := '{}'::jsonb;
begin
  if p_sections is not null and jsonb_typeof(p_sections) <> 'array'
     or p_items is not null and jsonb_typeof(p_items) <> 'array' then
    raise exception 'bad_payload' using errcode = '22023';
  end if;

  if jsonb_array_length(coalesce(p_sections, '[]'::jsonb)) > 0 then
    if exists (select 1 from jsonb_array_elements(p_sections) e
                where jsonb_typeof(e) <> 'object' or (e->>'key') is null) then
      raise exception 'bad_payload' using errcode = '22023';
    end if;
    if (select count(distinct e->>'key') <> count(*) from jsonb_array_elements(p_sections) e) then
      raise exception 'duplicate_section' using errcode = '22023';
    end if;

    -- id генеруємо тут, щоб зіставити мітку клієнта з новим розділом.
    -- CTE з volatile-функцією матеріалізується один раз: id однакові в
    -- обох місцях. owner_id проставляє тригер sections_sync_owner.
    with src as (
      select x.key, x.title, coalesce(x.position, e.ord::int) as position, gen_random_uuid() as id
        from jsonb_array_elements(p_sections) with ordinality as e(v, ord),
             jsonb_to_record(e.v) as x(key text, title text, position integer)
    ), ins as (
      insert into public.sections (id, list_id, title, position)
      select id, p_list_id, title, position from src
      returning id
    )
    select coalesce(jsonb_object_agg(src.key, src.id), '{}'::jsonb) into v_map
      from src
     where exists (select 1 from ins where ins.id = src.id);
  end if;

  if jsonb_array_length(coalesce(p_items, '[]'::jsonb)) = 0 then
    return;
  end if;

  if exists (select 1 from jsonb_array_elements(p_items) e where jsonb_typeof(e) <> 'object') then
    raise exception 'bad_payload' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_array_elements(p_items) e
              where (e->>'section_key') is not null and not v_map ? (e->>'section_key')) then
    raise exception 'section_not_in_list' using errcode = '23514';
  end if;

  -- owner_id проставляє тригер items_sync_owner; чужий список не пропустить
  -- політика items_insert_own — уся транзакція відкочується.
  -- price_target_set_at / price_target_hit_at — лише тригер items_price_target_state.
  insert into public.items (
    list_id, title, url, price, quantity, priority, note, variants, image_url,
    status, section_id, position, needs_title, currency, price_target
  )
  select p_list_id,
         x.title, x.url, x.price,
         coalesce(x.quantity, 1),
         coalesce(x.priority, 'medium'),
         x.note,
         coalesce(x.variants, '[]'::jsonb),
         x.image_url,
         coalesce(x.status, 'active'),
         (v_map->>x.section_key)::uuid,
         x.position,
         coalesce(x.needs_title, false),
         x.currency,
         x.price_target
    from jsonb_array_elements(p_items) with ordinality as e(v, ord),
         jsonb_to_record(e.v) as x(
           title text, url text, price numeric, quantity integer, priority public.item_priority,
           note text, variants jsonb, image_url text, status public.item_status,
           section_key text, position integer, needs_title boolean, currency text,
           price_target numeric
         )
   order by e.ord;
end;
$$;

-- ─────────────────────────────────────────────
-- Права (CLAUDE.md §3.4): ті самі, що й досі
-- ─────────────────────────────────────────────
-- create or replace гранти зберігає; повторюємо їх, щоб файл сам казав, хто
-- може це виконати.

revoke execute on function public.insert_list_contents(uuid, jsonb, jsonb)       from public, anon;
grant execute on function public.insert_list_contents(uuid, jsonb, jsonb)       to authenticated;

comment on function public.insert_list_contents(uuid, jsonb, jsonb) is
  'Внутрішня частина import_list, repeat_list і copy_items: розділи й позиції (разом із ціллю ціни, 8.16) в список власника під RLS.';
