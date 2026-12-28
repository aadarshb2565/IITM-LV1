select
  customer_id,
  email,
  segment,
  country,
  created_at,
  updated_at
from raw.customers
where customer_id is not null
