import { Text, View } from 'react-native';
import { defaultPeriod, Page, stamp, statuses } from './api';
import { Action, dates, Empty, Form, Link, Pages, Resource, useApp } from './controls';
import { s } from './ui';

type Summary = { item_id: string; title: string; is_listed: boolean; category_name: string;
  next_start: string | null; next_end: string; upcoming_windows: number; pending_requests: number };
type Window = { period_id: string; start_at: string; end_at: string; is_past: boolean };
type Calendar = { item: Summary; periods: Window[]; bookings: {
  loan_id: string; borrower_name: string; start_at: string; end_at: string; status: string;
}[] };

export function MyCalendar() {
  return <>
    <Text style={s.title}>Müsaitlik takvimim</Text>
    <Link label="Gelen talepler" to="/requests" params={{ direction: 'incoming' }} />
    <Resource<Page<Summary>>>{data => <>
      <Empty items={data.items} />
      {data.items.map(i => <View style={s.card} key={i.item_id}>
        <Text style={s.bold}>{i.title}</Text>
        <Text style={s.body}>{i.category_name} · {i.is_listed ? 'Yayında' : 'Yayında değil'}</Text>
        <Text style={s.label}>{i.upcoming_windows} aralık · {i.pending_requests} bekleyen talep</Text>
        {i.next_start && <Text style={s.body}>{stamp(i.next_start)} – {stamp(i.next_end)}</Text>}
        <Link label="Saatleri düzenle" to={'/items/' + i.item_id + '/availability'} />
      </View>)}
      <Pages data={data} />
    </>}</Resource>
  </>;
}

function WindowCard({ period }: { period: Window }) {
  const { route, submit } = useApp();
  const path = route.path + '/' + period.period_id;
  const initial = { start_date: period.start_at.slice(0, 10), start_time: period.start_at.slice(11, 16),
    end_date: period.end_at.slice(0, 10), end_time: period.end_at.slice(11, 16) };
  return <View style={s.card}>
    <Text style={s.label}>{stamp(period.start_at)} – {stamp(period.end_at)}</Text>
    {period.is_past && <Text style={s.body}>Süresi geçti</Text>}
    <Form fields={dates} initial={initial} label="Kaydet" folded="Düzenle"
      send={data => submit(path + '/edit', data)} />
    <Action label="Aralığı sil" path={path + '/delete'} warning="Bu müsaitlik aralığı kaldırılacak." />
  </View>;
}

export function Windows() {
  const { route, submit } = useApp();
  return <Resource<Calendar>>{({ item, periods, bookings }) => <>
    <Text style={s.title}>{item.title}</Text>
    <Text style={s.body}>İstanbul saati · YYYY-AA-GG · SS:DD</Text>
    <Form fields={dates} initial={defaultPeriod()} label="Ekle" folded="Yeni müsaitlik aralığı"
      send={data => submit(route.path, data)} />
    <Form fields={dates} initial={defaultPeriod()} label="Günlük aralıkları ekle" folded="Birden çok güne aynı saatleri ekle"
      hint="Başlangıç ve bitiş günü dahil, en fazla 60 gün."
      send={data => submit(route.path + '/bulk', Object.fromEntries(Object.entries(data).map(([k, v]) => ['bulk_' + k, v])))} />
    <Text style={s.bold}>Açık ödünçler</Text>
    <Empty items={bookings} />
    {bookings.map(b => <View style={s.card} key={b.loan_id}>
      <Text style={s.label}>{b.borrower_name} · {statuses[b.status]}</Text>
      <Link label={stamp(b.start_at) + ' – ' + stamp(b.end_at)} to={'/loans/' + b.loan_id} />
    </View>)}
    <Text style={s.bold}>Müsaitlik aralıkları</Text>
    <Empty items={periods} />
    {periods.map(p => <WindowCard key={p.period_id} period={p} />)}
  </>}</Resource>;
}
