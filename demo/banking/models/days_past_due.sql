select
    loan_id,
    max(days_late) as dpd,
    sum(shortfall) as overdue_amt
from stg_repayments
where shortfall > 0
group by loan_id
