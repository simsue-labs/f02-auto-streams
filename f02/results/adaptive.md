# Adaptive attacker

The attacker re-picks its spend every 30 days against the live scores, so this is
The closest thing to a best response inside the model (30-day EMA, 7-day timelock,
40% cap).

| env | metric | spend (USD) | revenue (USD) | profit (USD) |
| --- | --- | --- | --- | --- |
| bootstrap | volume | 4738 | 4386 | -353 |
| mature | volume | 1452 | 153 | -1299 |
| bootstrap | fees | 4738 | 4386 | -353 |
| mature | fees | 1452 | 153 | -1299 |
| bootstrap | clients | 2630 | 4502 | 1872 |
| mature | clients | 815 | 204 | -611 |
| bootstrap | composite | 3393 | 2884 | -509 |
| mature | composite | 500 | 0 | -500 |
