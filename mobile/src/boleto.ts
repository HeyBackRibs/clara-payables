function checkedField(field: string): string {
  let sum = 0;
  for (let i = 0; i < field.length; i++) {
    const product = Number(field[field.length - 1 - i]) * (2 - (i % 2));
    sum += product > 9 ? product - 9 : product;
  }
  return field + ((10 - (sum % 10)) % 10);
}

export function barcodeLine(raw: string): string | null {
  if (!/^[0-9]{44}$/.test(raw) || raw[0] === '8' || raw[3] !== '9') return null;
  const factor = raw.slice(5, 9);
  if (factor !== '0000' && factor < '1000') return null;

  // The general digit does not consume a weight in the modulo-11 cycle.
  let sum = 0;
  let weight = 2;
  for (let i = raw.length - 1; i >= 0; i--) {
    if (i === 4) continue;
    sum += Number(raw[i]) * weight;
    weight = weight === 9 ? 2 : weight + 1;
  }
  const check = 11 - (sum % 11);
  if (Number(raw[4]) !== (check >= 10 ? 1 : check)) return null;

  return (
    checkedField(raw.slice(0, 4) + raw.slice(19, 24)) +
    checkedField(raw.slice(24, 34)) +
    checkedField(raw.slice(34)) +
    raw.slice(4, 19)
  );
}
