// Hallmark · Stat-Led · modern-minimal · Clara · N9 / Ft2 · finance demo · no motion
import type { Dashboard } from './api';

// Native sRGB values for the web palette in payables/static/tokens.css.
export const colors = {
  paper: '#f6f8fc',
  white: '#ffffff',
  ink: '#10203e',
  navy: '#162c47',
  muted: '#526077',
  border: '#8592a8',
  rule: '#dce2ec',
  accent: '#285797',
  pressed: '#1b406f',
  mint: '#9aefd2',
  soft: '#eff3f8',
  blueWash: '#e6effc',
  green: '#116247',
  error: '#a52d27',
} as const;

export const space = { xs: 4, sm: 8, md: 16, lg: 24, xl: 32, xxl: 48 } as const;

export function paymentStatus({ status, schedule_paused }: Dashboard['payments']['payments'][number]) {
  const label = status.charAt(0) + status.slice(1).toLowerCase().replaceAll('_', ' ');
  const paused = status === 'AUTHORIZED' ||
    (schedule_paused && ['PENDING_APPROVAL', 'SCHEDULED', 'RETRY_SCHEDULED'].includes(status));
  return paused ? `${label} · paused` : label;
}

// The API sends decimal strings. Never pass a ledger amount through Number.
export function brl(centavos: string): string {
  if (!/^-?\d+$/.test(centavos)) throw new Error('Invalid centavos');
  const digits = centavos.replace(/^-?0*/, '').padStart(3, '0');
  const whole = digits.slice(0, -2).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  const sign = centavos.startsWith('-') && digits !== '000' ? '-' : '';
  return `${sign}R$ ${whole},${digits.slice(-2)}`;
}
