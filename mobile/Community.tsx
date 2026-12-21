import { Text, View } from 'react-native';
import { Page, roleName, stamp, Values } from './api';
import { Action, Empty, Form, Link, Pages, Resource, useApp } from './controls';
import { purple, s } from './ui';

type Review = { review_id: string; author_id: string; rating: number; comment: string | null; created_on: string };
type Reviews = { status: string; item_title: string; owner_id: string; borrower_id: string;
  owner_name: string; borrower_name: string; reviews: Review[] };
type Profile = { full_name: string; overall_rating: number | null; review_count: number; viewer_is_admin: boolean;
  ratings: { role: string; average_rating: string | null; review_count: number }[];
  received_reviews: (Review & { author_name: string; item_title: string; reviewed_role: string })[] };
type Notice = { notification_id: string; item_title: string; kind: string; is_read: boolean;
  created_at: string; loan_id: string | null; group_size: number | null };

function Stars({ review }: { review: Review }) {
  return <>
    <Text style={{ color: purple, fontWeight: '700' }}>{'★'.repeat(review.rating)} · {review.created_on}</Text>
    {review.comment && <Text style={s.body}>{review.comment}</Text>}
  </>;
}

export function LoanReviews() {
  const { user, route, submit } = useApp();
  return <Resource<Reviews>>{loan => {
    const owner = user.account_id === loan.owner_id;
    const own = loan.reviews.find(r => r.author_id === user.account_id);
    const other = loan.reviews.find(r => r.author_id !== user.account_id);
    const otherName = owner ? loan.borrower_name : loan.owner_name;
    return <>
      <Text style={s.title}>{loan.item_title}</Text>
      <Link label={otherName + ' · Puanlar'} to={'/accounts/' + (owner ? loan.borrower_id : loan.owner_id) + '/ratings'} />
      <Text style={s.bold}>Sana gelen yorum</Text>
      {other ? <Stars review={other} /> : <Text style={s.body}>Henüz yorum yok.</Text>}
      {loan.status === 'completed' && <>
        <Text style={s.bold}>Değerlendirmen</Text>
        {own && <Stars review={own} />}
        <Form initial={own} fields={[
          { key: 'rating', label: 'Puan', options: { '1': '1', '2': '2', '3': '3', '4': '4', '5': '5' } },
          { key: 'comment', label: 'Yorum (isteğe bağlı)', kind: 'long' },
        ]} label={own ? 'Yorumu güncelle' : 'Yorum gönder'}
          send={data => submit(own ? '/reviews/' + own.review_id + '/edit' : route.path, data)} />
        {own && <Action label="Yorumu sil" path={'/reviews/' + own.review_id + '/delete'}
          warning="Puanın ve yorumun kaldırılacak." />}
      </>}
    </>;
  }}</Resource>;
}

export function Ratings() {
  return <Resource<Profile>>{p => <>
    <Text style={s.title}>{p.full_name}</Text>
    <Text style={s.badge}>★ {p.overall_rating ?? '—'} · {p.review_count} değerlendirme</Text>
    <View style={s.card}>
      {p.ratings.map(r => <View style={s.spread} key={r.role}>
        <Text style={s.label}>{roleName(r.role)}</Text>
        <Text style={s.body}>{r.average_rating ?? '—'} / 5 · {r.review_count} yorum</Text>
      </View>)}
    </View>
    {p.received_reviews.map(r => <View style={s.card} key={r.review_id}>
      <Text style={s.bold}>{r.item_title}</Text>
      <Text style={s.label}>{r.author_name} · {roleName(r.reviewed_role)} rolüne</Text>
      <Stars review={r} />
      {p.viewer_is_admin && <Action label="Yönetici olarak sil" path={'/admin/reviews/' + r.review_id + '/delete'}
        warning={r.author_name + ' tarafından yazılan bu yorum silinecek.'} />}
    </View>)}
  </>}</Resource>;
}

const messages: Values = {
  accepted: 'Talebin kabul edildi.', rejected: 'Talebin reddedildi.',
  listing_removed: 'İlan kaldırıldığı için talebin reddedildi.', pickup: 'Teslim onaylandı.',
  return_reported: 'İade bildirildi. Lütfen iadeyi onayla.', returned: 'İade onaylandı. Şimdi yorum bırakabilirsin.',
  cancelled: 'Ödünç iptal edildi.',
};

export function Notifications() {
  return <>
    <Text style={s.title}>Bildirimler</Text>
    <Action label="Tümünü okundu işaretle" path="/notifications/read-all" />
    <Resource<Page<Notice>>>{data => <>
      <Empty items={data.items} />
      {data.items.map(n => {
        const path = '/notifications/' + n.notification_id;
        return <View key={n.notification_id} style={s.card}>
          <Text style={s.bold}>{!n.is_read && '● '}{n.item_title}{n.group_size ? ' ve ' + (n.group_size - 1) + ' ilan daha' : ''}</Text>
          <Text style={s.label}>{messages[n.kind]}</Text>
          <Text style={s.body}>{stamp(n.created_at)}</Text>
          {n.loan_id && <Action label="Ödüncü aç" path={path + '/open'} dest={r => '/loans/' + r.loan_id} />}
          {!n.is_read && <Action label="Okundu işaretle" path={path + '/read'} />}
          <Action label="Bildirimi sil" path={path + '/delete'} warning={n.item_title} />
        </View>;
      })}
      <Pages data={data} />
    </>}</Resource>
  </>;
}
