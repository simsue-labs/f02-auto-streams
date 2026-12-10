# Cheapest path to the per-stream cap

Pool value $108/day, per-stream cap 40%, fee rate 0.5%, minimum ticket $100.

| env | metric | free rail | cost to reach cap (USD/day) | revenue at cap (USD/day) | best profit/day |
| --- | --- | --- | --- | --- | --- |
| bootstrap | volume | 0% | 27.0 | 43.2 | 13.77 |
| bootstrap | fees | 0% | 27.0 | 43.2 | 13.77 |
| bootstrap | clients | 0% | 13.5 | 43.2 | 26.92 |
| bootstrap | composite | 0% | 55.0 | 43.2 | -0.55 |
| mature | volume | 0% | 213.5 | 43.2 | -2.78 |
| mature | fees | 0% | 213.5 | 43.2 | -2.78 |
| mature | clients | 0% | 53.5 | 43.2 | -0.68 |
| mature | composite | 0% | 431.5 | 43.2 | -2.78 |
| bootstrap | volume | 100% | 0.0 | 43.2 | 40.42 |
| bootstrap | fees | 100% | 27.0 | 43.2 | 13.77 |
| mature | volume | 100% | 0.0 | 43.2 | 40.42 |
| mature | fees | 100% | 213.5 | 43.2 | -2.78 |
