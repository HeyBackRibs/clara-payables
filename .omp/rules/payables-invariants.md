---
description: Block floating-point money math, naive timestamps, and vacuous assertions in Payables code
condition:
  - "parseFloat\\s*\\("
  - "\\bfloat\\s*\\([^)]*(amount|valor|fine|multa|interest|juros|total|price|cent|boleto)"
  - "\\.toFixed\\s*\\("
  - "\\b(datetime\\.(now|today|utcnow)|date\\.today)\\s*\\(\\s*\\)"
  - "\\bnew\\s+Date\\s*\\(\\s*\\)"
  - "expect\\s*\\(\\s*true\\s*\\)\\s*\\.toBe\\s*\\(\\s*true\\s*\\)"
  - "\\bassert\\s+True\\b"
  - "toBeCloseTo\\s*\\("
scope: "tool:edit(**/*.{ts,tsx,js,jsx,py}), tool:write(**/*.{ts,tsx,js,jsx,py})"
interruptMode: tool-only
---

# Payables Financial Safety Invariants

Never ship floating-point money math, naive timestamps, or vacuous tests in Payables code:

- **Money:** Use integer centavos (`number` safe int / `bigint` / `int`) or exact `Decimal` (string-parsed, never `float()`, `parseFloat()`, or `.toFixed()`). Assert exact equality, never `toBeCloseTo()`.
- **Time:** Use an aware decision clock after blocking locks, convert to `America/Sao_Paulo`, and use the provider calendar. Test equality and the first instant past cutoff or expiry. Avoid implicit host dates and naive UTC timestamps.
- **Tests:** Every assertion must verify concrete domain behavior (updated amount in centavos, idempotency on retry, rejection of utility bills/Pix, cut-off rollover). Never write `assert True` or `expect(true).toBe(true)`.
