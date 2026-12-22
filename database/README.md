# NexusAI sales database (MongoDB)

A sales system with six years of synthetic data (2021-01-01 to 2026-12-22) for testing NexusAI against an online MongoDB. All people, companies and figures are fictional.

## Run

```bash
cd database
npm install
cp .env.example .env      # put your connection string in .env (it is gitignored)
npm run seed              # first load; refuses to overwrite existing data
npm run seed:reset        # drop this script's collections and load again
npm run verify            # integrity checks only
```

`SCALE=0.3 npm run seed:reset` loads a smaller set of orders.

## Collections

| Area | Collections |
|---|---|
| Sales | `orders` (line items embedded), `payments`, `shipments`, `returns`, `daily_sales` |
| Customers | `customers`, `reviews`, `support_tickets` |
| Catalog | `products`, `categories`, `brands` |
| Supply | `suppliers`, `purchase_orders`, `inventory`, `stock_movements`, `warehouses` |
| Organisation | `regions`, `stores`, `employees`, `sales_targets`, `expenses` |
| Marketing | `marketing_campaigns`, `coupons` |
| Views | `v_order_lines`, `v_monthly_sales` |

Every collection has a strict `$jsonSchema` validator. Money is `Decimal128` in INR; dates are UTC.

## Reading the numbers

- Sales revenue is `orders.totals.grandTotal` (includes tax and shipping) where `status` is not `cancelled`.
- Net revenue also subtracts `orders.totals.refunded`.
- `daily_sales.revenue` is gross of refunds.

## Patterns planted in the data

- Festive peaks in October to December, slow January and February, about 18% yearly growth.
- A slowdown in April to June 2021.
- July to September 2026: Voltline Components stops delivering and Electronics stocks out (see `stock_movements.lostSales`).
- "Sonic Aurex Headphones" sold from June 2026 are returned much more often.
- "Monsoon Mega Sale 2026" spends the most and brings in little.

## Connecting from NexusAI

Create a separate database user with only the `read` role on `nexus_sales` (Atlas > Database Access) and use that in NexusAI, not the admin user. In the connection form use the cluster host, turn SRV on, set database `nexus_sales` and auth database `admin`.
