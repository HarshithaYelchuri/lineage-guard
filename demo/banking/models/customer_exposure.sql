select
    c.customer_id,
    c.customer_name,
    c.segment,
    count(e.loan_id) as open_loans,
    sum(e.balance) as total_balance,
    sum(e.net_exposure) as total_net_exposure
from stg_customers c
join loan_exposure e on e.customer_id = c.customer_id
group by 1, 2, 3
