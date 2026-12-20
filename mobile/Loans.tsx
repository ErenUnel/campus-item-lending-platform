import { Text, View } from 'react-native';
import { Page, roleName, Sent, stamp, statuses, Values } from './api';
import { Action, Choice, Empty, Link, Pages, Resource, useApp } from './controls';
import { money, range, s } from './ui';

type HistoryRow = { role: string; loan_id: string; item_title: string; other_party_id: string;
  other_party_name: string; start_at: string; end_at: string; status: string; is_overdue: boolean };
type Late = { loan_id: string; item_title: string; lender_name: string; borrower_name: string;
  lender_id: string; borrower_id: string; status: string; end_at: string; overdue_minutes: number;
  last_action: string; last_action_at: string | null };
type Timeline = HistoryRow & { owner_id: string; borrower_id: string; pickup_in_window: boolean;
  other_party_email: string | null; other_party_phone: string | null; total_price: string | null; is_expired: boolean;
  actions: string[]; events: { event_id: string; actor_id: string; occurred_at: string; to_status: string }[] };

export function Requests() {
  const { go, route } = useApp();
  const direction = route.params.direction ?? 'outgoing';
  const incoming = direction === 'incoming';
  return <>
    <Text style={s.title}>Taleplerim</Text>
    <Choice options={{ outgoing: 'Gönderdiklerim', incoming: 'Gelen talepler' }} value={direction}
      change={direction => go('/requests', { direction }, true)} />
    <Link label="Ödünç geçmişim" to="/account/history" />
    <Resource<Page<Sent>>>{data => <>
      <Empty items={data.items} />
      {data.items.map(item => {
        const path = '/requests/' + item.request_id;
        return <View key={item.request_id} style={s.card}>
          <View style={s.spread}>
            <Text style={[s.bold, { flex: 1 }]}>{item.title}</Text>
            <Text style={s.badge}>{statuses[item.status]}</Text>
          </View>
          <Text style={s.label}>{range(item)} · {money(item.price)}</Text>
          <Text style={s.body}>Talep zamanı · {stamp(item.created_at)}</Text>
          <Link label={item.owner + ' · Puanlar'} to={'/accounts/' + item.party_id + '/ratings'} />
          <Link label="İlan detayları" to={'/items/' + item.item_id} />
          {incoming && <Link label="Müsaitliği yönet" to={'/items/' + item.item_id + '/availability'} />}
          {item.expired && <Text style={s.body}>Süresi geçti</Text>}
          {item.conflict && <Text style={s.body}>Onaylanmış bir taleple çakışıyor.</Text>}
          {item.loan_id && <Link label="Ödünç detayları" to={'/loans/' + item.loan_id} />}
          {item.group_id ? <GroupActions item={item} incoming={incoming} /> : item.status === 'pending' && (incoming ? <>
            {!item.expired && !item.conflict && <Action primary label="Kabul et" path={path + '/accept'}
              warning={item.title + ' için çakışan diğer talepler otomatik reddedilecek.'}
              dest={r => '/loans/' + r.loan_id} message="Talep kabul edildi." />}
            <Action label="Reddet" path={path + '/reject'} warning={item.title + ' · ' + item.owner} />
          </> : <Action label="Talebi geri çek" path={path + '/withdraw'} warning={item.title + ' · ' + range(item)} />)}
        </View>;
      })}
      <Pages data={data} />
    </>}</Resource>
  </>;
}

// Bulk rental: a group is decided or withdrawn as a whole, with the buttons on its first row.
function GroupActions({ item, incoming }: { item: Sent; incoming: boolean }) {
  const path = '/requests/groups/' + item.group_id;
  const size = item.group_size ?? 0;
  return <>
    <Text style={s.badge}>{size} ilanlık grup · toplam {money(item.group_total)}</Text>
    {item.status === 'pending' && (!item.group_start ?
      <Text style={s.body}>Bu talep bir grubun parçası. Grubun işlemleri grubun ilk talebinde.</Text> :
      incoming ? <>
        {item.group_conflict && <Text style={s.body}>Gruptaki bir ilan onaylanmış bir taleple çakışıyor.</Text>}
        {!item.expired && !item.group_conflict && <Action primary label={'Hepsini kabul et (' + size + ')'}
          path={path + '/accept'} message={size + ' talep kabul edildi. Her ilan için ödünç açıldı.'}
          warning={item.owner + ' · ' + size + ' ilan birlikte kabul edilecek. Çakışan diğer talepler otomatik reddedilecek.'} />}
        <Action label={'Hepsini reddet (' + size + ')'} path={path + '/reject'}
          message={size + ' talep reddedildi.'} warning={item.owner + ' · ' + size + ' ilan birlikte reddedilecek.'} />
      </> : <Action label={'Hepsini geri çek (' + size + ')'} path={path + '/withdraw'}
        message={size + ' talep geri çekildi.'} warning={size + ' ilan · ' + range(item)} />)}
  </>;
}

export function History() {
  return <>
    <Text style={s.title}>Ödünç geçmişim</Text>
    <Link label="Geciken ödünçler" to="/loans/overdue" />
    <Resource<{ items: HistoryRow[] }>>{({ items }) => <>
      <Empty items={items} />
      {items.map(row => <View key={row.loan_id} style={s.card}>
        <Text style={s.bold}>{row.item_title}</Text>
        <Text style={s.badge}>{roleName(row.role)} · {statuses[row.status]}{row.is_overdue ? ' · Gecikti' : ''}</Text>
        <Text style={s.body}>{stamp(row.start_at)} – {stamp(row.end_at)}</Text>
        <Link label={row.other_party_name} to={'/accounts/' + row.other_party_id + '/ratings'} />
        <Link label="Ödünç detayları" to={'/loans/' + row.loan_id} />
      </View>)}
    </>}</Resource>
  </>;
}

export function Overdue() {
  const { user } = useApp();
  return <>
    <Text style={s.title}>Geciken ödünçler</Text>
    <Resource<{ items: Late[] }>>{({ items }) => <>
      <Empty items={items} />
      {items.map(row => <View key={row.loan_id} style={s.card}>
        <Text style={s.bold}>{row.item_title}</Text>
        <Text style={s.body}>{row.lender_name} → {row.borrower_name}</Text>
        <Text style={s.label}>{statuses[row.status]} · {Math.floor(row.overdue_minutes / 60)} sa {row.overdue_minutes % 60} dk gecikti</Text>
        <Text style={s.body}>Son teslim · {stamp(row.end_at)}</Text>
        {row.last_action_at && <Text style={s.body}>Son işlem · {statuses[row.last_action]} · {stamp(row.last_action_at)}</Text>}
        {[row.lender_id, row.borrower_id].includes(user.account_id) &&
          <Link label="Ödünç detayları" to={'/loans/' + row.loan_id} />}
      </View>)}
    </>}</Resource>
  </>;
}

const actions: Values = { pickup: 'Teslim edildi', cancel: 'Ödüncü iptal et',
  'report-return': 'İade ettim', 'confirm-return': 'İadeyi onayla' };

export function Loan() {
  const { route, user } = useApp();
  return <Resource<Timeline>>{loan => <>
    <Text style={s.body}>Ödünç #{loan.loan_id}</Text>
    <Text style={s.title}>{loan.item_title}</Text>
    <View style={s.card}>
      <Text style={s.badge}>{statuses[loan.status]}</Text>
      <Text style={s.label}>{stamp(loan.start_at)} – {stamp(loan.end_at)}</Text>
      <Text style={s.price}>{money(loan.total_price)}{loan.total_price && ' · Teslimde ödenir'}</Text>
      <Link label={loan.other_party_name + ' · Puanlar'} to={'/accounts/' + loan.other_party_id + '/ratings'} />
      {['awaiting_pickup', 'active', 'return_reported'].includes(loan.status) &&
        <Text selectable style={s.body}>{loan.other_party_email ?? loan.other_party_phone ?? 'Teslim noktasında buluşun.'}</Text>}
      {loan.status === 'awaiting_pickup' && !loan.pickup_in_window &&
        <Text style={s.body}>{loan.is_expired ? 'Teslim süresi geçti.' : 'Teslim başlangıcı · ' + stamp(loan.start_at)}</Text>}
    </View>
    {loan.actions.map(action => <Action key={action} primary={action !== 'cancel'}
      label={actions[action]} path={route.path + '/' + action} warning={loan.item_title + ' · ' + loan.other_party_name} />)}
    {loan.status === 'completed' && <Link label="Yorumlar ve puanlama" to={route.path + '/reviews'} />}
    <Text style={s.bold}>İşlem geçmişi</Text>
    {loan.events.map(event => <View key={event.event_id} style={s.card}>
      <Text style={s.label}>{statuses[event.to_status]} · {event.actor_id === user.account_id ? 'Sen' :
        event.actor_id === loan.other_party_id ? loan.other_party_name : 'Sistem'}</Text>
      <Text style={s.body}>{stamp(event.occurred_at)}</Text>
    </View>)}
  </>}</Resource>;
}
