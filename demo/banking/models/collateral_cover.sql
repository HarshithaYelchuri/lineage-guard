select
    loan_id,
    sum(market_value) as cover_value,
    count(*) as collateral_items
from collateral
group by loan_id
