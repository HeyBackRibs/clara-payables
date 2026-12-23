---
description: Block floating-point money math, naive timestamps, and vacuous assertions in Payables code
condition:
  - "parseFloat\\s*\\("
  - "\\bfloat\\s*\\([^)]*(amount|valor|fine|multa|interest|juros|total|price|cent|boleto)"
  - "\\.toFixed\\s*\\("
  - "datetime\\.(now|today)\\s*\\(\\s*\\)"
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
- **Time:** Always pass explicit `America/Sao_Paulo` timezone (`ZoneInfo("America/Sao_Paulo")` in Python or explicit timezone helpers in TS/JS) and evaluate cut-off against `provider_calendar.csv`. Never call naive `datetime.now()`, `datetime.today()`, or `new Date()`.
- **Tests:** Every assertion must verify concrete domain behavior (updated amount in centavos, idempotency on retry, rejection of utility bills/Pix, cut-off rollover). Never write `assert True` or `expect(true).toBe(true)`.
