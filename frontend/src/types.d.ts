interface TelegramWebApp {
  initData: string;
  ready(): void;
  expand(): void;
  close(): void;
  colorScheme?: 'light' | 'dark';
  themeParams?: Record<string, string>;
  HapticFeedback?: { impactOccurred(style: 'light' | 'medium' | 'heavy'): void; notificationOccurred(type: 'error' | 'success' | 'warning'): void };
}

interface Window { Telegram?: { WebApp?: TelegramWebApp } }
