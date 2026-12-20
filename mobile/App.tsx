import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, BackHandler, KeyboardAvoidingView, Modal, Platform,
  Pressable, ScrollView, Text, View,
} from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import { ArrowLeft, Bell, ClipboardList, Compass, LayoutGrid, RefreshCw, UserRound } from 'lucide-react-native';
import { ApiError, call, ResponseData, Session } from './api';
import { Navigation, NavigationContext, Route, useApp } from './controls';
import { Brand, Button, muted, paper, purple, s } from './ui';
import { AdminAccounts, AdminCategories, Auth, DemandReport, Menu, Profile } from './Accounts';
import { Catalog, Categories, Explore, ItemDetail, ItemForm } from './Catalog';
import { MyCalendar, Windows } from './Availability';
import { History, Loan, Overdue, Requests } from './Loans';
import { LoanReviews, Notifications, Ratings } from './Community';

const tabs = [
  { path: '/availability', label: 'Keşfet', icon: Compass },
  { path: '/items', label: 'Katalog', icon: LayoutGrid },
  { path: '/requests', label: 'Talepler', icon: ClipboardList },
  { path: '/notifications', label: 'Bildirim', icon: Bell },
  { path: '/menu', label: 'Hesabım', icon: UserRound },
];

function Screen() {
  const { user, route } = useApp();
  if (!user.name) return <Auth />;
  const path = route.path;
  switch (path) {
    case '/availability': return <Explore />;
    case '/items':
    case '/items/mine': return <Catalog />;
    case '/items/new': return <ItemForm />;
    case '/categories': return <Categories />;
    case '/availability/mine': return <MyCalendar />;
    case '/requests': return <Requests />;
    case '/account/history': return <History />;
    case '/loans/overdue': return <Overdue />;
    case '/notifications': return <Notifications />;
    case '/account': return <Profile />;
    case '/admin/accounts': return <AdminAccounts />;
    case '/admin/categories': return <AdminCategories />;
    case '/admin/category-demand': return <DemandReport />;
    case '/menu': return <Menu />;
  }
  if (path.endsWith('/ratings')) return <Ratings />;
  if (path.endsWith('/reviews')) return <LoanReviews />;
  if (path.endsWith('/availability')) return <Windows />;
  if (path.endsWith('/edit')) return <ItemForm />;
  if (path.startsWith('/items/')) return <ItemDetail />;
  if (path.startsWith('/loans/')) return <Loan />;
  return <Text style={s.error}>Sayfa bulunamadı.</Text>;
}

type Confirmation = { title: string; body: string; action: () => void };
const home = { path: '/availability', params: {} };

function Shell() {
  const [user, setUser] = useState<Session>();
  const [stack, setStack] = useState<Route[]>([home]);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [unread, setUnread] = useState(0);
  const [dialog, setDialog] = useState<Confirmation>();
  const sending = useRef(false);
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const route = stack[stack.length - 1];

  const start = useCallback((auth: Session) => {
    setUser(auth);
    setDialog(undefined);
    setStack([home]);
    setUnread(0);
    setRevision(n => n + 1);
  }, []);

  const expire = useCallback(() => {
    setUser(undefined);
    setNotice('');
    setError('');
    call<Session>('/session').then(start).catch(e => setError(e.message));
  }, [start]);

  useEffect(() => {
    let active = true;
    call<Session>('/session').then(auth => {
      if (active) start(auth);
    }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [start]);

  useEffect(() => {
    if (!user?.name) return;
    let current = true;
    call<{ unread: number }>('/notifications/count').then(result => {
      if (current) setUnread(result.unread);
    }).catch(e => { if (current && e.status === 401) expire(); });
    return () => { current = false; };
  }, [user, revision, expire]);

  const reset = useCallback(() => {
    setRevision(n => n + 1);
    setError('');
    setNotice('');
  }, []);
  const back = useCallback(() => {
    if (sending.current) return;
    reset();
    setStack(old => old.length > 1 ? old.slice(0, -1) : [home]);
  }, [reset]);

  useEffect(() => {
    const handler = BackHandler.addEventListener('hardwareBackPress', () => {
      if (stack.length === 1) return false;
      back();
      return true;
    });
    return () => handler.remove();
  }, [back, stack]);

  const go: Navigation['go'] = (path, params = {}, replace = false) => {
    if (sending.current) return;
    reset();
    setStack(old => [...(replace ? old.slice(0, -1) : old), { path, params }]);
  };

  const submit: Navigation['submit'] = async (path, data = {}, dest, message) => {
    if (sending.current || !user) return;
    sending.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (['/login', '/logout', '/register', '/verify', '/verify/resend'].includes(path)) {
        start(await call<Session>(path, user.csrf, data));
        if (message) setNotice(message);
        return;
      }
      const result = await call<ResponseData>(path, user.csrf, data);
      if (path === '/account/close') {
        expire();
        return;
      }
      if (path === '/account/edit') setUser({ ...user, name: data.full_name.trim() });
      if (dest) {
        const target = typeof dest === 'string' ? dest : dest(result);
        setStack(old => {
          const previous = old.map(page => page.path).lastIndexOf(target);
          if (previous >= 0) return old.slice(0, previous + 1);
          const removeForm = route.path.endsWith('/edit') || route.path.endsWith('/new');
          return [...(removeForm ? old.slice(0, -1) : old), { path: target, params: {} }];
        });
      }
      setRevision(n => n + 1);
      let text = message ?? 'İşlem tamamlandı.';
      if (result.deleted === false) text = 'İlan yayından kaldırıldı. Talep geçmişi korundu.';
      if (result.count) text = result.count + ' aralık eklendi.';
      if (result.rejected) text += ' Çakışan ' + result.rejected + ' talep reddedildi.';
      setNotice(text);
    } catch (e) {
      if (e instanceof ApiError && ((e.status === 401 && user.name) || e.status === 410 ||
        (e.status === 403 && e.message.includes('verified')))) expire();
      setError(e instanceof Error ? e.message : 'İşlem tamamlanamadı.');
      scroll.current?.scrollTo({ y: 0 });
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };

  if (!user) return <View style={[s.screen, s.content]}>
    <Brand />
    {error ? <><Text style={s.error}>{error}</Text><Button label="Tekrar bağlan" action={expire} /></> :
      <ActivityIndicator color={purple} />}
  </View>;

  const nav: Navigation = { user, route, busy, go, back, submit, expire, refresh: reset,
    confirm: (title, body, action) => setDialog({ title, body, action }) };
  return <NavigationContext.Provider value={nav}>
    <KeyboardAvoidingView style={s.screen} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <View style={[s.spread, { paddingHorizontal: 18, paddingVertical: 8 }]}>
        <View style={s.row}>
          {stack.length > 1 && <Pressable accessibilityLabel="Geri" style={s.icon} onPress={back}>
            <ArrowLeft color={purple} />
          </Pressable>}
          <Brand />
        </View>
        {user.name && <Pressable disabled={busy} accessibilityLabel="Yenile" style={s.icon} onPress={reset}>
          <RefreshCw size={20} color={muted} />
        </Pressable>}
      </View>
      <ScrollView ref={scroll} key={revision} keyboardShouldPersistTaps="handled" contentContainerStyle={s.content}>
        {error !== '' && <Text accessibilityRole="alert" style={s.error}>{error}</Text>}
        {notice !== '' && <Text style={s.price}>{notice}</Text>}
        <Screen />
      </ScrollView>
      {user.name && <View style={s.nav}>
        {tabs.map(({ path, label, icon: Icon }) => {
          const color = (tabs.some(tab => tab.path === route.path) ? route.path : stack[0].path) === path ? purple : muted;
          return <Pressable key={path} accessibilityRole="tab" style={s.tab} disabled={busy}
            onPress={() => { reset(); setStack([{ path, params: {} }]); }}>
            <Icon color={color} size={22} />
            <Text style={[s.label, { fontSize: 12, color }]}>{label}</Text>
            {path === '/notifications' && unread > 0 && <Text style={{ position: 'absolute', right: 3, top: 0,
              backgroundColor: purple, color: 'white', paddingHorizontal: 5, borderRadius: 10, fontSize: 11 }}>
              {unread > 99 ? '99+' : unread}
            </Text>}
          </Pressable>;
        })}
      </View>}
      <Modal transparent visible={!!dialog} animationType="slide" onRequestClose={() => setDialog(undefined)}>
        <View style={s.overlay}>
          <View style={s.sheet}>
            <ScrollView contentContainerStyle={s.content}>
              <Text style={s.title}>{dialog?.title}</Text>
              <Text style={s.body}>{dialog?.body}</Text>
              <Button label="Onayla" action={() => { setDialog(undefined); dialog?.action(); }} />
              <Button secondary label="Vazgeç" action={() => setDialog(undefined)} />
            </ScrollView>
          </View>
        </View>
      </Modal>
    </KeyboardAvoidingView>
  </NavigationContext.Provider>;
}

export default function App() {
  return <SafeAreaProvider>
    <StatusBar style="dark" />
    <SafeAreaView style={{ flex: 1, backgroundColor: paper }}><Shell /></SafeAreaView>
  </SafeAreaProvider>;
}
