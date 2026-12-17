import {Alert, Button, Card, Form, InputGroup, Label, TextField} from '@heroui/react';
import {useState, type FormEvent} from 'react';
import {csrfToken} from '../lib/api';
import {BrandMark, IconEye, IconEyeOff} from '../lib/icons';

type LoginError = 'password' | 'throttled' | 'unavailable' | null;

const MESSAGES: Record<Exclude<LoginError, null>, {title: string; text: string}> = {
  password: {title: 'Неверный пароль', text: 'Проверьте раскладку и попробуйте ещё раз.'},
  throttled: {title: 'Слишком много попыток', text: 'Вход временно закрыт. Попробуйте снова через 15 минут.'},
  unavailable: {title: 'Сервер не ответил', text: 'Проверьте соединение и повторите вход через минуту.'},
};

/** Fresh login token: the server issues it with the login page and keeps it 10 minutes. */
async function freshToken(): Promise<string> {
  const page = await (await fetch('/_vsl/login', {credentials: 'same-origin', cache: 'no-store'})).text();
  const meta = new DOMParser().parseFromString(page, 'text/html').querySelector<HTMLMetaElement>('meta[name="csrf-token"]');
  return meta ? meta.content : '';
}

async function attempt(password: string, token: string): Promise<'ok' | 'expired' | Exclude<LoginError, null>> {
  const response = await fetch('/_vsl/login', {
    method: 'POST',
    credentials: 'same-origin',
    redirect: 'manual',
    headers: {'Content-Type': 'application/x-www-form-urlencoded'},
    body: new URLSearchParams({csrf: token, password}),
  });
  // Success is a 303 to the dashboard; with redirect: 'manual' it is an opaque redirect.
  if (response.type === 'opaqueredirect' || response.status === 303) return 'ok';
  if (response.status === 429) return 'throttled';
  if (response.status === 403) {
    const data = (await response.json().catch(() => null)) as {error?: string} | null;
    return data && data.error === 'login expired' ? 'expired' : 'password';
  }
  return 'unavailable';
}

export function LoginPage() {
  const [password, setPassword] = useState('');
  const [visible, setVisible] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<LoginError>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!password || pending) return;
    setPending(true);
    setError(null);
    try {
      let result = await attempt(password, csrfToken());
      // The page stayed open longer than the token lives: renew it once, silently.
      if (result === 'expired') result = await attempt(password, await freshToken());
      if (result === 'ok') {
        location.assign('/_vsl/dashboard');
        return;
      }
      setError(result === 'expired' ? 'unavailable' : result);
    } catch {
      setError('unavailable');
    }
    setPending(false);
  }

  const message = error ? MESSAGES[error] : null;
  return (
    <main className="flex min-h-dvh items-center justify-center px-4 py-10">
      <Card className="w-full max-w-sm shadow-surface">
        <Card.Header className="items-start gap-4">
          <BrandMark size={44} />
          <div className="flex flex-col gap-1">
            <Card.Title className="text-2xl font-semibold tracking-tight">VSL-аналитика</Card.Title>
            <Card.Description>Воронки и удержание · вход в панель</Card.Description>
          </div>
        </Card.Header>
        <Card.Content>
          <Form className="flex flex-col gap-4" onSubmit={submit}>
            <TextField isRequired autoFocus name="password" value={password} onChange={setPassword}>
              <Label>Пароль панели</Label>
              <InputGroup fullWidth>
                <InputGroup.Input
                  autoComplete="current-password"
                  maxLength={200}
                  placeholder="Введите пароль"
                  type={visible ? 'text' : 'password'}
                />
                <InputGroup.Suffix>
                  <Button
                    isIconOnly
                    aria-label={visible ? 'Скрыть пароль' : 'Показать пароль'}
                    size="sm"
                    variant="ghost"
                    onPress={() => setVisible(v => !v)}
                  >
                    {visible ? <IconEyeOff /> : <IconEye />}
                  </Button>
                </InputGroup.Suffix>
              </InputGroup>
            </TextField>
            {message && (
              <Alert status={error === 'password' ? 'danger' : 'warning'}>
                <Alert.Indicator />
                <Alert.Content>
                  <Alert.Title>{message.title}</Alert.Title>
                  <Alert.Description>{message.text}</Alert.Description>
                </Alert.Content>
              </Alert>
            )}
            <Button fullWidth isDisabled={!password} isPending={pending} size="lg" type="submit">
              {pending ? 'Проверяем…' : 'Войти'}
            </Button>
          </Form>
        </Card.Content>
        <Card.Footer>
          <p className="text-xs text-muted">Сеанс действует 8 часов. Даты и время по настройкам панели.</p>
        </Card.Footer>
      </Card>
    </main>
  );
}
