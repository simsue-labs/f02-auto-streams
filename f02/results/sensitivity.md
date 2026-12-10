# Sensitivity of the break-even pool

Reference environment: $40/day honest fees, 40 paying clients, 0.4 retention, composite metric. `break_even_pool` is the largest open-pool value at which reaching the per-stream cap is unprofitable.

## fee_rate

| value | cost to cap (USD/day) | break-even pool (USD/day) |
| --- | --- | --- |
| 0.0025 | 44.8 | 112.1 |
| 0.005 | 54.8 | 137.1 |
| 0.01 | 74.7 | 186.7 |
| 0.02 | 105.6 | 264.0 |

## min_ticket_usd

| value | cost to cap (USD/day) | break-even pool (USD/day) |
| --- | --- | --- |
| 50.0 | 44.8 | 112.1 |
| 100.0 | 54.8 | 137.1 |
| 250.0 | 83.5 | 208.7 |
| 500.0 | 118.1 | 295.2 |

## client_cap

| value | cost to cap (USD/day) | break-even pool (USD/day) |
| --- | --- | --- |
| 10 | 39.8 | 99.6 |
| 40 | 54.8 | 137.1 |
| 100 | 52.8 | 132.0 |

## stream_cap

| value | cost to cap (USD/day) | break-even pool (USD/day) |
| --- | --- | --- |
| 0.2 | 19.8 | 99.0 |
| 0.3 | 33.9 | 113.1 |
| 0.4 | 54.8 | 137.1 |
| 0.5 | 98.4 | 196.8 |

