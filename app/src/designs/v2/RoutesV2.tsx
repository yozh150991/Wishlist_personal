import { Suspense, lazy } from 'react';
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom';
import { useI18n } from '../../lib/i18n';
import NotFoundV2 from './screens/NotFoundV2';
import LoginV2 from './screens/LoginV2';
import RegisterV2 from './screens/RegisterV2';
import ResetV2 from './screens/ResetV2';
import NewPasswordV2 from './screens/NewPasswordV2';
import PrivacyV2 from './screens/PrivacyV2';
import { RequireAuthV2, ShellV2 } from './ShellV2';
import { ChunkBoundary } from './ChunkBoundary';
import { isGuestPath } from '../../lib/guestPath';
// Стилі — у головному пакеті: їх ділять усі екрани (ADR-065).
import './v2.css';

/** Гостьова — лінива: свій чанк, який власнику, що відкрив застосунок, не потрібен. */
const guestChunk = () => import('./screens/GuestV2');
const GuestV2 = lazy(guestChunk);

/**
 * Попросити чанк гостьової ще до першого рендера — паралельно зі словником
 * мови, на який чекає `main.tsx` (ROADMAP 8.24). Інакше гість чекав би на них
 * поспіль: спершу словник, потім рендер, і лише тоді — чанк. Модуль браузер
 * завантажує раз, тож `lazy` нижче отримає той самий. Помилку тут ковтаємо:
 * якщо чанк не приїде, `lazy` спробує знову й покаже `ChunkBoundary`.
 *
 * Екрани власника наперед не просимо: без сесії адреса веде на `/login`, і
 * чанк був би марним, а в установленому застосунку він і так у кеші.
 */
export function preloadScreens(pathname: string): void {
  if (isGuestPath(pathname)) void guestChunk().catch(() => undefined);
}

/** Екрани власника — один лінивий чанк на всіх (див. `OwnerScreens.ts`). */
const owner = () => import('./OwnerScreens');
const ListsV2 = lazy(() => owner().then((m) => ({ default: m.ListsV2 })));
const NewListV2 = lazy(() => owner().then((m) => ({ default: m.NewListV2 })));
const ListV2 = lazy(() => owner().then((m) => ({ default: m.ListV2 })));
const SharesV2 = lazy(() => owner().then((m) => ({ default: m.SharesV2 })));
const GiftsV2 = lazy(() => owner().then((m) => ({ default: m.GiftsV2 })));
const SettingsV2 = lazy(() => owner().then((m) => ({ default: m.SettingsV2 })));
const AddV2 = lazy(() => owner().then((m) => ({ default: m.AddV2 })));
const SearchV2 = lazy(() => owner().then((m) => ({ default: m.SearchV2 })));

/**
 * Таблиця маршрутів застосунку.
 *
 * З ADR-065 версія дизайну одна: v1 прибрано (ROADMAP, «Дизайн v2», крок 9),
 * разом із перемикачем у Налаштуваннях, `?design=` і атрибутом `data-design`.
 * Усе з `src/lib/` — дані, вигляд, офлайн-кеш, черга змін — як і раніше.
 *
 * Гостьові адреси: `/l/…` — гостьова сторінка (ADR-041); старі `/s/…` (їх
 * роздавала v1 до кроку 5г) ведуть на ту саму `/l/…` — токен, ключ гостя й
 * броні ті самі (ADR-057, п. 2).
 *
 * `/add` — «Додати в Wishlist» із системного «Поділитися» (крок 4б): без
 * каркаса, бо це аркуш поверх магазину. Невідома адреса — «Сторінки немає».
 */
/**
 * `/lists/:id/preview` — окрема сторінка превʼю з v1. У v2 превʼю — аркуш на
 * сторінці списку, тож стара адреса (закладка, історія) веде туди ж.
 */
function PreviewRedirect() {
  const { id = '' } = useParams();
  return <Navigate to={`/lists/${id}`} replace />;
}

/**
 * `/s/{токен}…` → `/l/{токен}…` з тим самим хвостом (`/g/{ключ}`) і
 * параметрами. Особисте посилання з ключем далі обробляє гостьова: ключ ляже
 * в браузер і зникне з адреси (ADR-035, п. 4).
 */
function LegacyGuestRedirect() {
  const { token = '', '*': rest = '' } = useParams();
  const { search } = useLocation();
  return <Navigate to={`/l/${token}${rest ? `/${rest}` : ''}${search}`} replace />;
}

function Loading() {
  const { t } = useI18n();
  return (
    <div className="v2-boot" role="status" aria-live="polite">
      <span className="v2-sr">{t('common.loading')}</span>
    </div>
  );
}

function Guest() {
  return (
    <ChunkBoundary>
      <Suspense fallback={<Loading />}>
        <GuestV2 />
      </Suspense>
    </ChunkBoundary>
  );
}

export default function AppRoutes() {
  return (
    <Routes>
      {/* Гостьова. Особисте посилання: ключ ляже в браузер і зникне з адреси (ADR-035). */}
      <Route path="/l/:token" element={<Guest />} />
      <Route path="/l/:token/g/:key" element={<Guest />} />
      {/* Відписка з гостьового листа (ADR-054): секрет зникає з адреси одразу. */}
      <Route path="/l/:token/u/:mailToken" element={<Guest />} />
      <Route path="/s/:token/*" element={<LegacyGuestRedirect />} />

      <Route path="/login" element={<LoginV2 />} />
      <Route path="/register" element={<RegisterV2 />} />
      <Route path="/reset" element={<ResetV2 />} />
      <Route path="/update-password" element={<NewPasswordV2 />} />
      {/* Публічна: на неї посилається екран згоди Google (DEPLOY.md, 4.1). */}
      <Route path="/privacy" element={<PrivacyV2 />} />

      <Route
        path="/add"
        element={
          <RequireAuthV2>
            <ChunkBoundary>
              <Suspense fallback={<Loading />}>
                <AddV2 />
              </Suspense>
            </ChunkBoundary>
          </RequireAuthV2>
        }
      />

      <Route
        element={
          <RequireAuthV2>
            <ShellV2 />
          </RequireAuthV2>
        }
      >
        <Route path="/lists" element={<ListsV2 />} />
        <Route path="/lists/new" element={<NewListV2 />} />
        {/* Пошук по всіх списках (ROADMAP 8.11); запит — у стані історії, не в адресі. */}
        <Route path="/search" element={<SearchV2 />} />
        <Route path="/lists/:id" element={<ListV2 />} />
        <Route path="/lists/:id/preview" element={<PreviewRedirect />} />
        <Route path="/shares" element={<SharesV2 />} />
        <Route path="/gifts" element={<GiftsV2 />} />
        <Route path="/settings" element={<SettingsV2 />} />
      </Route>

      <Route path="/" element={<Navigate to="/lists" replace />} />
      <Route path="*" element={<NotFoundV2 />} />
    </Routes>
  );
}
