import { Pressable, Text, View } from 'react-native';
import { CategoryRow, conditions, defaultPeriod, Page, query, Results, Slot, Values } from './api';
import { Action, dates, Empty, Field, Form, Link, Pages, Resource, useApp } from './controls';
import { Button, Category, money, range, s } from './ui';

type Item = {
  item_id: string; title: string; category_name: string; category_id: string; description: string;
  condition: string; pickup_location: string; owner_id: string; owner_name: string;
  hourly_price: string | null; daily_price: string | null; is_listed: boolean; category_active: boolean;
  unlisted_by_admin: boolean; request_count?: number;
};
type Detail = Item & { owner: boolean; visible: boolean; admin: boolean; examples: (string | null)[] };
type Listings = Page<Item> & { total: number; categories: CategoryRow[] };

function categoryOptions(rows: CategoryRow[]): Values {
  return Object.fromEntries(rows.map(c => [c.category_id, c.name]));
}

function rates(item: Item) {
  if (item.hourly_price === null) return 'Ücretsiz';
  const daily = item.daily_price ?? (Number(item.hourly_price) * 24).toFixed(2);
  return money(item.hourly_price) + '/saat · ' + money(daily) + '/gün';
}

function hiddenReason(item: Item) {
  if (item.unlisted_by_admin) return 'Yönetici yayından kaldırdı.';
  if (!item.category_active) return 'Kategori pasif. Aktif bir kategori seç.';
  return 'Yayında değil';
}

export function Categories() {
  return <>
    <Text style={s.title}>Kategoriler</Text>
    <Resource<{ items: CategoryRow[] }>>{({ items }) => <View style={s.card}>
      <Empty items={items} />
      {items.map(c => <Link key={c.category_id} label={c.name + ' · ' + c.item_count}
        to="/items" params={{ category: c.category_id }} />)}
    </View>}</Resource>
  </>;
}

export function Catalog() {
  const { user, route, go } = useApp();
  const mine = route.path.endsWith('/mine');
  return <>
    <Text style={s.title}>{mine ? 'İlanlarım' : 'Katalog'}</Text>
    {!mine && <Link label="Kategorilere göz at" to="/categories" />}
    {user.role === 'student' && <Button label="Yeni ilan oluştur" action={() => go('/items/new')} />}
    <Resource<Listings>>{data => <>
      {!mine && <>
        <Form folded="Ara, filtrele ve sırala" initial={route.params} label="Uygula"
          fields={[
            { key: 'q', label: 'Anahtar kelime' },
            { key: 'category', label: 'Kategori', options: { '': 'Tümü', ...categoryOptions(data.categories) } },
            { key: 'condition', label: 'Ürün durumu', options: { '': 'Tümü', ...conditions } },
            { key: 'price', label: 'Ücret', options: { '': 'Tümü', free: 'Ücretsiz', paid: 'Ücretli' } },
            { key: 'max_price', label: 'En yüksek saatlik fiyat (₺)', kind: 'price' },
            { key: 'sort', label: 'Sırala', initial: 'newest', options: {
              newest: 'Yeni', oldest: 'Eski', title: 'A–Z', condition: 'Durum', popular: 'En çok istenen',
            } },
          ]} send={values => go('/items', values, true)} />
        <View style={s.card}>
          <Text style={s.bold}>{data.total ?? 0} ilan</Text>
          <Link label="Filtreleri temizle" action={() => go('/items', {}, true)} />
        </View>
      </>}
      <Empty items={data.items} />
      {data.items.map(i => <Pressable key={i.item_id} accessibilityRole="button" style={s.card}
        onPress={() => go('/items/' + i.item_id)}>
        <View style={s.row}>
          <Category category={i.category_name} />
          <View style={{ flex: 1 }}>
            <Text style={s.bold}>{i.title}</Text>
            <Text style={s.body}>{i.owner_name} · {conditions[i.condition]}</Text>
          </View>
        </View>
        <Text style={s.body}>{i.pickup_location}{i.request_count != null ? ' · ' + i.request_count + ' talep' : ''}</Text>
        <Text style={s.price}>{rates(i)}</Text>
        {!i.is_listed && <Text style={s.badge}>{hiddenReason(i)}</Text>}
      </Pressable>)}
      <Pages data={data} />
    </>}</Resource>
  </>;
}

export function ItemDetail() {
  const { route, go } = useApp();
  const path = route.path;
  return <Resource<Detail>>{i => <>
    <Text style={s.title}>{i.title}</Text>
    {!i.visible && <Text style={s.badge}>{hiddenReason(i)}</Text>}
    <View style={s.card}>
      <Text style={s.label}>{i.category_name} · {conditions[i.condition]}</Text>
      <Text style={s.body}>{i.description}</Text>
      <Text style={s.label}>Teslim yeri · {i.pickup_location}</Text>
      <Link label={i.owner_name + ' · Puanlar'} to={'/accounts/' + i.owner_id + '/ratings'} />
    </View>
    <View style={s.card}>
      <Text style={s.price}>{rates(i)}</Text>
      {i.hourly_price && <>
        {i.examples.map((value, index) => <View key={index} style={s.spread}>
          <Text style={s.body}>{['2 saat', '1 gün', '3 gün', '1 hafta'][index]}</Text>
          <Text style={s.label}>{money(value)}</Text>
        </View>)}
        <Text style={s.body}>Ödeme teslim sırasında ilan sahibine yapılır.</Text>
      </>}
    </View>
    {i.owner && !i.admin ? <>
      <Button label="Müsaitliği yönet" action={() => go(path + '/availability')} />
      <Link label="İlanı düzenle" to={path + '/edit'} />
      {i.is_listed ? <Action path={path + '/unlist'} label="Yayından kaldır" warning={i.title} /> :
        !i.unlisted_by_admin && i.category_active && <Action path={path + '/list'} label="Yeniden yayınla" />}
      <Action label="İlanı sil" path={path + '/delete'} warning="Talep geçmişi varsa ilan yalnızca yayından kaldırılır."
        dest="/items/mine" />
    </> : i.admin ? i.is_listed && <Action label="Yönetici olarak kaldır" path={'/admin' + path + '/unlist'}
      warning="İlan sahibi bu ilanı yeniden yayınlayamayacak." /> :
      <Button label="Uygun saatleri bul" action={() => go('/availability', { item_id: i.item_id })} />}
  </>}</Resource>;
}

export function ItemForm() {
  const { route, submit } = useApp();
  const create = route.path === '/items/new';
  return <Resource<{ item: Partial<Item>; categories: CategoryRow[] }>>{({ item, categories }) => <>
    <Text style={s.title}>{create ? 'Yeni ilan' : 'İlanı düzenle'}</Text>
    <Form label="İlanı kaydet" initial={item} hint="Ücretsiz ilan için fiyatları boş bırak."
      fields={[
        { key: 'title', label: 'İlan adı' },
        { key: 'description', label: 'Açıklama', kind: 'long' },
        { key: 'category_id', label: 'Kategori', options: categoryOptions(categories) },
        { key: 'condition', label: 'Ürün durumu', options: conditions, initial: 'good' },
        { key: 'pickup_location', label: 'Teslim noktası' },
        { key: 'hourly_price', label: 'Saatlik fiyat (₺)', kind: 'price' },
        { key: 'daily_price', label: 'Günlük fiyat (₺)', kind: 'price' },
      ]} send={values => submit(create ? '/items' : route.path, values, r => '/items/' + r.item_id, 'İlan kaydedildi.')} />
  </>}</Resource>;
}

function Result({ item }: { item: Slot }) {
  const { confirm, submit, go } = useApp();
  const { item_id, start_date, start_time, end_date, end_time, price } = item;
  return <View style={s.card}>
    <Pressable accessibilityRole="button" style={s.row} onPress={() => go('/items/' + item_id)}>
      <Category category={item.category} />
      <View style={{ flex: 1 }}>
        <Text style={s.bold}>{item.title}</Text>
        <Text style={s.body}>{item.category} · {conditions[item.condition]}</Text>
      </View>
    </Pressable>
    <Text style={s.body}>{item.location}</Text>
    <Link label={item.owner + ' · Puanlar'} to={'/accounts/' + item.owner_id + '/ratings'} />
    {item.window && <Text style={s.body}>Müsaitlik · {range(item.window)}</Text>}
    {!item.full && <Text style={s.badge}>Kısmi eşleşme · {range(item)}</Text>}
    <View style={s.spread}>
      <Text style={s.price}>{money(price)}</Text>
      <Button label="Ödünç iste" action={() => confirm('Ödünç iste',
        [item.title, item.owner, item.location, range(item), 'Toplam · ' + money(price)].join('\n'),
        () => submit('/requests', { item_id, start_date, start_time, end_date, end_time,
          expected_price: price ?? 'free' }, '/requests', 'Talebin gönderildi.'))} />
    </View>
  </View>;
}

export function Explore() {
  const { route, user, go } = useApp();
  const { item_id, ...filters } = route.params;
  const fields: Field[] = [{ key: 'q', label: 'Eşya adı veya açıklama' }, ...dates];
  const values = { ...defaultPeriod(), ...filters };
  return <>
    <Text style={s.body}>Merhaba, {user.name?.split(' ')[0]}</Text>
    <Text style={s.title}>Ne arıyorsun?</Text>
    {item_id && <Link label="Tüm ilanlarda ara" action={() => go('/availability', filters, true)} />}
    <Resource<{ items: CategoryRow[] }> url="/categories">{({ items }) =>
      <Form initial={values} folded={'Ara · ' + range(values)} label="Uygun eşyaları bul"
        hint="İstanbul saati · YYYY-AA-GG · SS:DD"
        fields={[...fields, { key: 'category_id', label: 'Kategori', options: { '': 'Tümü', ...categoryOptions(items) } }]}
        send={data => go('/availability', item_id ? { ...data, item_id } : data, true)} />
    }</Resource>
    <Resource<Results> url={query('/availability', { ...defaultPeriod(), ...route.params })}>{data => <>
      <Text style={s.bold}>{data.total} uygun zaman aralığı</Text>
      {data.items.length === 0 && <Text style={s.body}>Başka bir eşya veya zaman aralığı dene.</Text>}
      {data.items.map(item => <Result key={item.item_id + item.start_date + item.start_time} item={item} />)}
      <Pages data={data} />
    </>}</Resource>
  </>;
}
