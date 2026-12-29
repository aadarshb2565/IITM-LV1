select
  order_id,
  customer_id,
  status,
  amount_cents,
  currency,
  event_ts,
  updated_at
from raw.orders
where order_id is not null
