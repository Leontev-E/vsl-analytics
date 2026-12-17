import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import {I18nProvider} from 'react-aria-components';
import '../styles.css';
import {LoginPage} from './LoginPage';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <I18nProvider locale="ru-RU">
      <LoginPage />
    </I18nProvider>
  </StrictMode>,
);
