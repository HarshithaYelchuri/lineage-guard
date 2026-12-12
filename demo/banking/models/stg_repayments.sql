select
    *,
    due_amt - coalesce(paid_amt, 0) as shortfall,
    date_diff('day', due_on, coalesce(paid_on, current_date)) as days_late
from repayments
