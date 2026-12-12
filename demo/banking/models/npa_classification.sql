with latest as (
    select * from loans_snapshot
    where status <> 'CLOSED'
)

select
    latest.loan_id,
    latest.customer_id,
    outstanding_amt,
    coalesce(d.dpd, 0) as dpd,
    case
        when coalesce(d.dpd, 0) > 365 then 'LOSS'
        when coalesce(d.dpd, 0) > 180 then 'DOUBTFUL'
        when coalesce(d.dpd, 0) > 90 then 'SUBSTANDARD'
        else 'STANDARD'
    end as asset_class
from latest
left join days_past_due d on d.loan_id = latest.loan_id
