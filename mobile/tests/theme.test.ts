import { brl } from '../src/theme';

test.each([
  ['0', 'R$ 0,00'],
  ['9', 'R$ 0,09'],
  ['10210', 'R$ 102,10'],
  ['-120005', '-R$ 1.200,05'],
  ['9007199254740993', 'R$ 90.071.992.547.409,93'],
])('renders %s centavos exactly', (value, expected) => {
  expect(brl(value)).toBe(expected);
});

test('rejects decimal reais instead of silently rounding them', () => {
  expect(() => brl('10.25')).toThrow('Invalid centavos');
});
