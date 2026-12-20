import { Text, View } from 'react-native';
import Campus from './Campus';
import { CategoryRow, day, Values } from './api';
import { Action, Choice, Empty, Field, Form, Link, Resource, useApp } from './controls';
import { Button, s } from './ui';

const email: Field = { key: 'email', label: 'İTÜ e-posta adresi', hint: 'adın@itu.edu.tr', kind: 'email' };
const password: Field = { key: 'password', label: 'Şifre', kind: 'password' };
const name: Field = { key: 'full_name', label: 'Ad soyad' };
const contact: Field = { key: 'contact_method', label: 'İletişim tercihi', initial: 'at_pickup',
  options: { at_pickup: 'Teslim noktasında buluş', campus_email: 'İTÜ e-postamı paylaş', phone: 'Telefonumu paylaş' } };
// Needed only for "phone"; the other participant sees it only while a loan is open.
const phone: Field = { key: 'phone_number', label: 'Telefon numarası (telefonu seçersen)', hint: '0532 123 45 67', kind: 'phone' };

export function Auth() {
  const { user, route, go, submit } = useApp();
  if (user.pending) return <>
    <Text style={s.title}>E-postanı doğrula</Text>
    <Resource<{ email: string }> url="/verify">{info =>
      <Text style={s.body}>{info.email} adresine gelen 6 haneli kodu 15 dakika içinde gir.</Text>
    }</Resource>
    <Form fields={[{ key: 'code', label: 'Doğrulama kodu', kind: 'number' }]}
      label="Doğrula" send={values => submit('/verify', values)} />
    <Action path="/verify/resend" label="Yeni kod gönder" message="Yeni kod gönderildi." />
    <Action path="/logout" label="Girişe dön" />
  </>;
  if (route.path === '/register') return <>
    <Text style={s.title}>Hesap oluştur</Text>
    <Form fields={[name, { key: 'student_no', label: 'Öğrenci numarası', kind: 'number' }, email,
      { ...password, hint: 'En az 8 karakter' }, { ...password, key: 'password_confirm', label: 'Şifre tekrarı' }, contact, phone]}
      label="Kod gönder" send={values => submit('/register', values)} />
    <Link label="Girişe dön" to="/login" />
  </>;
  return <>
    <View style={s.hero}><Campus /></View>
    <Text style={s.title}>Kampüste paylaş.</Text>
    <Text style={s.body}>İhtiyacın olan eşyayı bul, uygun saati seç ve ödünç iste.</Text>
    <Form fields={[email, password]} label="Giriş yap" send={values => submit('/login', values)} />
    <Button secondary label="Yeni hesap oluştur" action={() => go('/register')} />
  </>;
}

type Account = { account_id: string; email: string; student_no: string; full_name: string;
  role: string; is_active: boolean; has_history: boolean; contact_method: string; phone_number: string | null };

export function Menu() {
  const { user } = useApp();
  return <>
    <Text style={s.title}>{user.name}</Text>
    <View style={s.card}>
      <Link label="Profil ve iletişim" to="/account" />
      <Link label="Puanlarım ve yorumlarım" to={'/accounts/' + user.account_id + '/ratings'} />
      <Link label="Ödünç geçmişim" to="/account/history" />
      <Link label="Geciken ödünçler" to="/loans/overdue" />
    </View>
    {user.role === 'student' && <View style={s.card}>
      <Link label="İlanlarım" to="/items/mine" />
      <Link label="Yeni ilan oluştur" to="/items/new" />
      <Link label="Müsaitlik takvimim" to="/availability/mine" />
    </View>}
    {user.role === 'admin' && <>
      <Text style={s.bold}>Yönetim</Text>
      <View style={s.card}>
        <Link label="Hesap yönetimi" to="/admin/accounts" />
        <Link label="Kategori yönetimi" to="/admin/categories" />
        <Link label="Kategori talep raporu" to="/admin/category-demand" />
      </View>
    </>}
    <Action label="Çıkış yap" path="/logout" warning="Bu cihazdaki oturumun kapatılacak." />
  </>;
}

export function Profile() {
  const { submit, confirm } = useApp();
  return <Resource<Account>>{a => <>
    <Text style={s.title}>Profilim</Text>
    <Text style={s.body}>{a.email} · {a.student_no}</Text>
    <Form fields={[name, contact, phone]} initial={a} label="Kaydet"
      send={data => submit('/account/edit', data)} />
    <Form folded="Hesabımı kapat" fields={[password]} label="Hesabı kapat"
      send={data => confirm('Hesabı kapat', 'İlanların yayından kalkacak ve bekleyen talepler kapanacak. Geçmişin korunacak.',
        () => submit('/account/close', data))} />
  </>}</Resource>;
}

export function AdminAccounts() {
  const { route, go, user } = useApp();
  return <>
    <Text style={s.title}>Hesap yönetimi</Text>
    <Choice options={{ all: 'Tümü', active: 'Aktif', inactive: 'Kapalı' }}
      value={route.params.status ?? 'all'} change={status => go(route.path, { status }, true)} />
    <Resource<{ items: Account[] }>>{({ items }) => <>
      <Empty items={items} />
      {items.map(a => <View key={a.account_id} style={s.card}>
        <Text style={s.bold}>{a.full_name}</Text>
        <Text style={s.body}>{a.student_no} · {a.email}</Text>
        <Text style={s.label}>{a.role === 'admin' ? 'Yönetici' : 'Öğrenci'} · {a.is_active ? 'Aktif' : 'Kapalı'}</Text>
        <Link label="Puanlar ve yorumlar" to={'/accounts/' + a.account_id + '/ratings'} />
        {a.account_id !== user.account_id && <>
          <Action label={a.is_active ? 'Hesabı kapat' : 'Yeniden etkinleştir'}
            path={'/admin/accounts/' + a.account_id + '/status'} data={{ action: a.is_active ? 'deactivate' : 'activate' }}
            warning={a.full_name + ' için hesap durumu değiştirilecek.'} />
          {!a.has_history && <Action label="Hesabı sil" path={'/admin/accounts/' + a.account_id + '/delete'}
            warning={a.full_name + ' hesabı kalıcı olarak silinecek.'} />}
        </>}
      </View>)}
    </>}</Resource>
  </>;
}

export function AdminCategories() {
  const { submit, confirm } = useApp();
  const fields: Field[] = [{ key: 'name', label: 'Kategori adı' },
    { key: 'is_active', label: 'Durum', options: { on: 'Aktif', off: 'Pasif' }, initial: 'on' }];
  function save(data: Values, id?: string) {
    const action = () => submit('/admin/categories' + (id ? '/' + id + '/edit' : ''), data);
    if (id && data.is_active === 'off') confirm('Kategoriyi pasife al', 'Bu kategorinin ilanları yayından kalkar.', action);
    else action();
  }
  return <>
    <Text style={s.title}>Kategori yönetimi</Text>
    <Form fields={fields} label="Ekle" folded="Yeni kategori" send={data => save(data)} />
    <Resource<{ items: CategoryRow[] }>>{({ items }) => items.map(c => <View key={c.category_id} style={s.card}>
      <Text style={s.bold}>{c.name} · {c.is_active ? 'Aktif' : 'Pasif'}</Text>
      <Form folded="Düzenle" label="Kaydet" fields={fields}
        initial={{ name: c.name, is_active: c.is_active ? 'on' : 'off' }} send={data => save(data, c.category_id)} />
      <Action label="Kategoriyi sil" path={'/admin/categories/' + c.category_id + '/delete'}
        warning={c.name + ' kategorisi silinecek.'} />
    </View>)}</Resource>
  </>;
}

type Demand = CategoryRow & { request_count: number; accepted_count: number;
  requests_per_listing: string | null; acceptance_rate: string | null };

export function DemandReport() {
  const { go, route } = useApp();
  return <>
    <Text style={s.title}>Kategori talebi</Text>
    <Form label="Raporu getir" initial={route.params} fields={[
      { key: 'start_date', label: 'Başlangıç (YYYY-AA-GG)', initial: day(-30) },
      { key: 'end_date', label: 'Bitiş (YYYY-AA-GG)', initial: day() },
    ]} send={values => go(route.path, values, true)} />
    {route.params.start_date && <Resource<{ items: Demand[] }>>{({ items }) => <>
      <Empty items={items} />
      {items.map(row => <View key={row.category_id} style={s.card}>
        <Text style={s.bold}>{row.name}</Text>
        <Text style={s.body}>{row.item_count} ilan · {row.request_count} talep · {row.accepted_count} kabul</Text>
        <Text style={s.label}>İlan başına talep {row.requests_per_listing ?? '—'} · Kabul {row.acceptance_rate == null ? '—' : '%' + row.acceptance_rate}</Text>
      </View>)}
    </>}</Resource>}
  </>;
}
