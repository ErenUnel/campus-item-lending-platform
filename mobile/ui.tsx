import { ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { BookOpen, Calculator, Camera, ChevronLeft, ChevronRight, Dumbbell, Headphones, Package, School } from 'lucide-react-native';
import type { Period } from './api';

export const ink = '#282452';
export const purple = '#5840D8';
export const muted = '#686781';
export const paper = '#FAF9FE';

export function Button({ label, action, secondary, busy, children }: {
  label: string; action: () => void; secondary?: boolean; busy?: boolean; children?: ReactNode;
}) {
  return <Pressable accessibilityRole="button" disabled={busy} onPress={action}
    style={({ pressed }) => [s.button, secondary && s.secondary, pressed && { opacity: 0.75 }]}>
    {busy ? <ActivityIndicator color={secondary ? purple : 'white'} /> : <>
      <Text style={[s.bold, { color: secondary ? purple : 'white' }]}>{label}</Text>{children}
    </>}
  </Pressable>;
}

export function Brand() {
  return <View style={s.row}>
    <View style={s.logo}><School size={21} color="white" /></View>
    <Text style={[s.bold, { fontSize: 19, letterSpacing: -0.6 }]}>Kampüs Paylaş</Text>
  </View>;
}

export function Category({ category }: { category: string }) {
  const Icon = /book|study/i.test(category) ? BookOpen : /calculator/i.test(category) ? Calculator :
    /photo/i.test(category) ? Camera : /sport/i.test(category) ? Dumbbell :
    /computer/i.test(category) ? Headphones : Package;
  return <View style={s.category}><Icon color={purple} size={24} /></View>;
}

export function Pager({ page, next, load }: { page: number; next: boolean; load: (page: number) => void }) {
  if (page === 1 && !next) return null;
  return <View style={[s.row, { justifyContent: 'center' }]}>
    <Pressable accessibilityLabel="Önceki sayfa" disabled={page === 1} onPress={() => load(page - 1)} style={s.icon}>
      <ChevronLeft color={page === 1 ? '#aaa' : purple} />
    </Pressable>
    <Text style={s.bold}>{page}</Text>
    <Pressable accessibilityLabel="Sonraki sayfa" disabled={!next} onPress={() => load(page + 1)} style={s.icon}>
      <ChevronRight color={!next ? '#aaa' : purple} />
    </Pressable>
  </View>;
}

export function dateLabel(date: string) {
  const parsed = new Date(date + 'T12:00:00Z');
  if (!Number.isFinite(parsed.getTime())) return date;
  return parsed.toLocaleDateString('tr-TR', {
    day: 'numeric', month: 'short', timeZone: 'Europe/Istanbul',
  });
}

export function range(p: Period) {
  const end = p.start_date === p.end_date ? '' : dateLabel(p.end_date) + ' ';
  return dateLabel(p.start_date) + ' · ' + p.start_time + ' – ' + end + p.end_time;
}

export function money(price: string | null) {
  return price === null ? 'Ücretsiz' : '₺' + price.replace(/\.00$/, '').replace('.', ',');
}

export const s = StyleSheet.create({
  screen: { flex: 1, width: '100%', maxWidth: 540, alignSelf: 'center', backgroundColor: paper },
  content: { padding: 20, gap: 16, paddingBottom: 36 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  spread: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  title: { fontSize: 30, fontWeight: '800', letterSpacing: -1, color: ink },
  bold: { color: ink, fontSize: 16, fontWeight: '700' },
  label: { color: ink, fontWeight: '600', fontSize: 14 },
  body: { color: muted, lineHeight: 21, fontSize: 14 },
  logo: { backgroundColor: purple, padding: 8, borderRadius: 13 },
  hero: { aspectRatio: 2, backgroundColor: '#E3DFFF', overflow: 'hidden', borderRadius: 26 },
  field: { backgroundColor: 'white', borderWidth: 1, borderColor: '#E0DFF0', paddingHorizontal: 14,
    minHeight: 54, borderRadius: 16, gap: 10, flexDirection: 'row', alignItems: 'center' },
  input: { flex: 1, minWidth: 0, color: ink, fontSize: 16, paddingVertical: 12 },
  button: { backgroundColor: purple, minHeight: 52, borderRadius: 16, flexDirection: 'row',
    justifyContent: 'center', alignItems: 'center', gap: 10, paddingHorizontal: 16 },
  secondary: { backgroundColor: '#EFECFF' },
  icon: { minHeight: 44, minWidth: 44, alignItems: 'center', justifyContent: 'center' },
  card: { borderWidth: 1, borderColor: '#E7E5F2', borderRadius: 20, backgroundColor: 'white', padding: 16, gap: 12 },
  category: { padding: 12, backgroundColor: '#F0EEFF', borderRadius: 16 },
  price: { fontWeight: '700', fontSize: 15, color: '#166449' },
  badge: { fontSize: 13, fontWeight: '600', paddingVertical: 6, paddingHorizontal: 10,
    borderRadius: 10, overflow: 'hidden', backgroundColor: '#EFECFF', color: purple },
  nav: { flexDirection: 'row', backgroundColor: 'white', paddingVertical: 10, borderTopWidth: 1, borderColor: '#ECEAF3' },
  tab: { flex: 1, alignItems: 'center', gap: 5, paddingVertical: 4 },
  overlay: { flex: 1, justifyContent: 'flex-end', backgroundColor: '#17123870' },
  sheet: { alignSelf: 'center', width: '100%', maxWidth: 540, maxHeight: '90%', backgroundColor: paper,
    borderTopLeftRadius: 26, borderTopRightRadius: 26 },
  error: { color: '#972342', backgroundColor: '#FFE9ED', padding: 14, borderRadius: 12, overflow: 'hidden' },
});
