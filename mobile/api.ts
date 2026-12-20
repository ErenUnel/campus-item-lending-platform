import { Platform } from 'react-native';

export type Session = { name: string | null; csrf: string; account_id: string; role: 'student' | 'admin'; pending: boolean };
export type Period = { start_date: string; start_time: string; end_date: string; end_time: string };
type Booking = Period & { title: string; owner: string; price: string | null };
export type Slot = Booking & {
  item_id: string; owner_id: string; category: string; condition: string; location: string; full: boolean; window: Period;
};
export type Sent = Booking & {
  request_id: string; item_id: string; loan_id: string | null; conflict: boolean; party_id: string; created_at: string; status: 'pending' | 'accepted' | 'rejected' | 'withdrawn'; expired: boolean;
  // Bulk rental: requests sent together are accepted, rejected or withdrawn as one group.
  group_id: string | null; group_size: number | null; group_total: string | null; group_conflict: boolean; group_start: boolean;
};
export type Page<T> = { items: T[]; page: number; has_next: boolean };
export type Results = Page<Slot> & { total: number; categories: CategoryRow[] };

const host = Platform.OS === 'web' ? '' :
  process.env.EXPO_PUBLIC_API_URL?.replace(/\/$/, '') ||
  (Platform.OS === 'android' ? 'http://10.0.2.2:5000' : 'http://127.0.0.1:5000');

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export async function call<T>(path: string, csrf?: string, data: object = {}): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(host + '/api/v1' + path, {
      credentials: 'include',
      signal: controller.signal,
      ...(csrf ? {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(data),
      } : {}),
    });
    const result = await response.json();
    if (!response.ok) throw new ApiError(result.error || 'İşlem tamamlanamadı.', response.status);
    return result;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new Error('Sunucuya ulaşılamadı. Bağlantını ve API adresini kontrol et.');
  } finally {
    clearTimeout(timeout);
  }
}

export type CategoryRow = { category_id: string; name: string; is_active: boolean; item_count: number };
export type Values = Record<string, string>;
export type ResponseData = {
  item_id?: string; loan_id?: string; rejected?: number; deleted?: boolean; count?: number;
  members?: number; loan_ids?: string[];
};

export function query(path: string, params: Values) {
  const pairs = Object.entries(params).filter(([, value]) => value !== '')
    .map(([k, v]) => encodeURIComponent(k) + '=' + encodeURIComponent(v));
  return pairs.length ? path + '?' + pairs.join('&') : path;
}

export function day(offset = 0) {
  return new Date(Date.now() + offset * 86400000).toLocaleDateString('sv-SE', { timeZone: 'Europe/Istanbul' });
}

export function defaultPeriod(): Period {
  return { start_date: day(1), end_date: day(1), start_time: '10:00', end_time: '14:00' };
}

export function stamp(iso: string) {
  return new Date(iso).toLocaleString('tr-TR', {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
    timeZone: 'Europe/Istanbul',
  });
}

export const statuses: Values = {
  pending: 'Bekliyor', rejected: 'Reddedildi', accepted: 'Kabul edildi', withdrawn: 'Geri çekildi',
  awaiting_pickup: 'Teslim bekliyor', active: 'Ödünçte', return_reported: 'İade bildirildi',
  completed: 'Tamamlandı', cancelled: 'İptal edildi',
};
export const conditions: Values = { new: 'Yeni', good: 'İyi', fair: 'Orta', worn: 'Yıpranmış' };
export const roleName = (role: string) => role === 'borrower' ? 'Ödünç alan' : 'Ödünç veren';
