select
  customer_id,
  count(*)::int as order_count,
  sum(amount_cents)::bigint as gross_amount_cents,
  min(event_ts) as first_order_ts,
  max(event_ts) as last_order_ts,
  now() as updated_at
from {{ ref('stg_orders') }}
group by customer_id
