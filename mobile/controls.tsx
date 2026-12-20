import { createContext, ReactNode, useContext, useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, Text, TextInput, View } from 'react-native';
import { ChevronRight, Eye, EyeOff } from 'lucide-react-native';
import { ApiError, call, Page, query, ResponseData, Session, Values } from './api';
import { Button, muted, Pager, purple, s } from './ui';

export type Route = { path: string; params: Values };
export type Destination = string | ((result: ResponseData) => string);
export type Navigation = {
  user: Session; busy: boolean; route: Route;
  go: (path: string, params?: Values, replace?: boolean) => void;
  back: () => void; refresh: () => void; expire: () => void;
  submit: (path: string, data?: Values, destination?: Destination, message?: string) => void;
  confirm: (title: string, body: string, action: () => void) => void;
};
export const NavigationContext = createContext<Navigation | null>(null);
export const useApp = () => useContext(NavigationContext)!;

export function Resource<T>({ children, url }: { children: (data: T) => ReactNode; url?: string }) {
  const { route, expire, refresh } = useApp();
  const [data, setData] = useState<T>();
  const [error, setError] = useState('');
  const path = url ?? query(route.path, route.params);
  useEffect(() => {
    let current = true;
    call<T>(path).then(result => {
      if (current) setData(result);
    }).catch(e => {
      if (!current) return;
      if (e instanceof ApiError && e.status === 401) expire();
      else setError(e.message);
    });
    return () => { current = false; };
  }, [path, expire]);
  if (error) return <><Text style={s.error}>{error}</Text><Button secondary label="Tekrar dene" action={refresh} /></>;
  if (!data) return <ActivityIndicator color={purple} />;
  return <>{children(data)}</>;
}

export function Link({ label, to, params, action }: {
  label: string; to?: string; params?: Values; action?: () => void;
}) {
  const { go } = useApp();
  return <Pressable accessibilityRole="button" onPress={action ?? (() => go(to!, params))}
    style={({ pressed }) => [s.spread, { minHeight: 40, flexShrink: 1, opacity: pressed ? 0.5 : 1 }]}>
    <Text style={[s.label, { color: purple, flex: 1 }]}>{label}</Text>
    <ChevronRight size={18} color={purple} />
  </Pressable>;
}

export function Action({ label, path, data, dest, warning, primary, message }: {
  label: string; path: string; data?: Values; dest?: Destination;
  warning?: string; primary?: boolean; message?: string;
}) {
  const { submit, confirm, busy } = useApp();
  const act = () => submit(path, data, dest, message);
  return <Button label={label} secondary={!primary} busy={busy}
    action={warning ? () => confirm(label, warning, act) : act} />;
}

export type Field = {
  key: string; label: string; hint?: string; options?: Values; initial?: string;
  kind?: 'password' | 'email' | 'number' | 'price' | 'long' | 'phone';
};
export const dates: Field[] = [
  { key: 'start_date', label: 'Başlangıç tarihi', hint: 'YYYY-AA-GG' },
  { key: 'start_time', label: 'Başlangıç saati', hint: 'SS:DD' },
  { key: 'end_date', label: 'Bitiş tarihi', hint: 'YYYY-AA-GG' },
  { key: 'end_time', label: 'Bitiş saati', hint: 'SS:DD' },
];

export function Choice({ options, value, change }: {
  options: Values; value: string; change: (key: string) => void;
}) {
  return <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 7 }}>
    {Object.entries(options).map(([key, label]) =>
      <Pressable key={key} accessibilityRole="radio" accessibilityState={{ checked: key === value }}
        onPress={() => change(key)} style={{ paddingVertical: 10, paddingHorizontal: 13,
          borderRadius: 14, backgroundColor: value === key ? purple : '#EFECFF' }}>
        <Text style={[s.label, { color: value === key ? 'white' : purple }]}>{label}</Text>
      </Pressable>)}
  </View>;
}

export function Form({ fields, initial = {}, label, send, folded, hint }: {
  fields: Field[]; initial?: object; label: string; send: (values: Values) => void;
  folded?: string; hint?: string;
}) {
  const { busy } = useApp();
  const [show, setShow] = useState(!folded);
  const [visible, setVisible] = useState(false);
  const [values, setValues] = useState<Values>(() => Object.fromEntries(fields.map(f =>
    [f.key, String((initial as Values)[f.key] ?? f.initial ?? '')])));
  return <View style={s.card}>
    {folded && <Link label={show ? 'Kapat' : folded} action={() => setShow(!show)} />}
    {show && <>
      {hint && <Text style={s.body}>{hint}</Text>}
      {fields.map(({ key, label: name, hint: placeholder, options, kind }) => {
        const change = (v: string) => setValues(old => ({ ...old, [key]: v }));
        return <View key={key} style={{ gap: 7 }}>
          <Text style={s.label}>{name}</Text>
          {options ? <Choice value={values[key]} options={options} change={change} /> :
            <View style={s.field}>
              <TextInput accessibilityLabel={name} value={values[key]} onChangeText={change}
                placeholder={placeholder} placeholderTextColor={muted} autoCapitalize="none"
                secureTextEntry={kind === 'password' && !visible} autoCorrect={false}
                multiline={kind === 'long'} style={[s.input, kind === 'long' && { minHeight: 90 }]}
                keyboardType={kind === 'email' ? 'email-address' : kind === 'number' ? 'number-pad' :
                  kind === 'price' ? 'decimal-pad' : kind === 'phone' ? 'phone-pad' : 'default'}
                onSubmitEditing={kind !== 'long' && key === fields.at(-1)?.key ? () => send(values) : undefined} />
              {kind === 'password' &&
                <Pressable accessibilityLabel="Şifre görünürlüğü" style={s.icon} onPress={() => setVisible(!visible)}>
                  {visible ? <EyeOff color={muted} size={20} /> : <Eye color={muted} size={20} />}
                </Pressable>}
            </View>}
        </View>;
      })}
      <Button label={label} busy={busy} action={() => send(values)} />
    </>}
  </View>;
}

export function Pages<T>({ data }: { data: Page<T> }) {
  const { go, route } = useApp();
  return <Pager page={data.page} next={data.has_next}
    load={page => go(route.path, { ...route.params, page: String(page) }, true)} />;
}

export function Empty({ items }: { items: unknown[] }) {
  return items.length === 0 ? <Text style={s.body}>Gösterilecek kayıt yok.</Text> : null;
}
