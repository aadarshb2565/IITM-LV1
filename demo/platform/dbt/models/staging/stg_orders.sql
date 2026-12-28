select
  order_id,
  customer_id,
  status,
  amount_cents,
  currency,
  event_ts,
  updated_at,
  nonexistent_column -- injected defect
from raw.orders
where order_id is not null
