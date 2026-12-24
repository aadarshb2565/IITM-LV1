select
  date_trunc('day', event_ts)::date as day,
  count(*)::int as order_count,
  sum(amount_cents)::bigint as gross_amount_cents,
  now() as updated_at
from {{ ref('stg_orders') }}
group by 1
order by 1
